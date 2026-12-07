"""视觉 Agent 工具离线单元测试（P3.7）：mock OCR，验证注册、可见性、有界输出与错误映射。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from agent.agent_tools import build_tools  # noqa: E402
from agent.llm import prompts  # noqa: E402
from agent.task.runner import MAX_TOOL_RESULT, normalize_result  # noqa: E402
from vision.src.runtime import ModelMissingError, VisionConfig  # noqa: E402
from vision.src.schemas import Element, Observation  # noqa: E402
from vision.src import tools as vision_tools_pkg  # noqa: E402
from vision.src.tools import observe as observe_tool  # noqa: E402
from vision.src.tools import register_vision_tools  # noqa: E402

OBSERVE_TARGET = "vision.src.tools.observe.pipeline.observe"

REGISTRY_KEYS = ("_TOOL_SCHEMAS", "_TOOL_REGISTRY", "_TOOL_META")


def make_observation(n_elements, frame_id="frame-test", total=None):
    elements = [
        Element(
            element_id=f"e{i + 1}",
            text=f"按钮{i:03d}这是一个用于撑大JSON体积的长文本标签",
            bbox_px=[i, 0, i + 80, 30],
            confidence=0.9,
        )
        for i in range(n_elements)
    ]
    return Observation(
        frame_id=frame_id,
        width=1280,
        height=720,
        screenshot_ref=f"vision/artifacts/frames/{frame_id}.png",
        elements=elements,
        total=total if total is not None else n_elements,
        truncated=False,
        page_url="https://example.test/",
    )


class RegistrySnapshotCase(unittest.TestCase):
    """快照/还原全局工具注册表，避免污染其他用例。"""

    def setUp(self):
        self._snapshot = tuple(
            (list(getattr(build_tools, k)), dict(getattr(build_tools, k)) if k != "_TOOL_SCHEMAS" else None)
            for k in REGISTRY_KEYS
        )
        self._schemas_snapshot = list(build_tools._TOOL_SCHEMAS)
        self._registry_snapshot = dict(build_tools._TOOL_REGISTRY)
        self._meta_snapshot = dict(build_tools._TOOL_META)
        self._prompts_snapshot = dict(prompts.PROMPTS)
        vision_tools_pkg._REGISTERED = False

    def tearDown(self):
        build_tools._TOOL_SCHEMAS[:] = self._schemas_snapshot
        build_tools._TOOL_REGISTRY.clear()
        build_tools._TOOL_REGISTRY.update(self._registry_snapshot)
        build_tools._TOOL_META.clear()
        build_tools._TOOL_META.update(self._meta_snapshot)
        prompts.PROMPTS.clear()
        prompts.PROMPTS.update(self._prompts_snapshot)
        vision_tools_pkg._REGISTERED = False


class TestRegistration(RegistrySnapshotCase):
    def test_01_disabled_by_default(self):
        with mock.patch.dict(os.environ, {"VISION_TOOLS_ENABLED": ""}):
            self.assertFalse(register_vision_tools())
        self.assertNotIn("vision_observe", build_tools._TOOL_REGISTRY)
        self.assertNotIn("vision_operator", prompts.PROMPTS)

    def test_02_enabled_registers(self):
        with mock.patch.dict(os.environ, {"VISION_TOOLS_ENABLED": "1"}):
            self.assertTrue(register_vision_tools())
        self.assertIn("vision_observe", build_tools._TOOL_REGISTRY)
        self.assertIn("vision_extract", build_tools._TOOL_REGISTRY)
        self.assertIn("vision_operator", prompts.PROMPTS)
        # 慢工具元数据
        meta = build_tools.get_tool_meta()["vision_observe"]
        self.assertTrue(meta["slow"])
        self.assertEqual(meta["timeout"], observe_tool._TIMEOUT)
        # 对外工具表包含观察类工具（public=True），动作类工具将来 public=False
        public_names = [s["function"]["name"] for s in build_tools.get_tools(include_private=False)]
        self.assertIn("vision_observe", public_names)
        self.assertIn("vision_extract", public_names)

    def test_03_idempotent(self):
        with mock.patch.dict(os.environ, {"VISION_TOOLS_ENABLED": "1"}):
            self.assertTrue(register_vision_tools())
            count = len(build_tools._TOOL_SCHEMAS)
            self.assertTrue(register_vision_tools())
            self.assertEqual(len(build_tools._TOOL_SCHEMAS), count)


class TempArtifactCase(unittest.TestCase):
    """独立 artifact 目录，避免污染真实 artifacts。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = VisionConfig(env={"VISION_ARTIFACT_DIR": self.tmp.name})
        self._orig_cfg = observe_tool._CFG
        observe_tool._CFG = self.cfg

    def tearDown(self):
        observe_tool._CFG = self._orig_cfg
        self.tmp.cleanup()


class TestVisionObserve(TempArtifactCase):
    def test_requires_source(self):
        result = observe_tool.vision_observe()
        self.assertEqual(result["error"], "capture_failed")
        result = observe_tool.vision_observe(image_path="a.png", page_url="https://x")
        self.assertEqual(result["error"], "capture_failed")

    def test_model_missing_mapping(self):
        with mock.patch(OBSERVE_TARGET, side_effect=ModelMissingError("paddleocr 未安装")):
            result = observe_tool.vision_observe(image_path="x.png")
        self.assertEqual(result["error"], "model_missing")

    def test_bounded_output(self):
        obs = make_observation(300)
        with mock.patch(OBSERVE_TARGET, return_value=obs):
            result = observe_tool.vision_observe(image_path="x.png")
        self.assertTrue(result["truncated"])
        self.assertGreater(result["returned"], 0)
        self.assertLess(result["returned"], 300)
        text = normalize_result(result)
        self.assertLessEqual(len(text), MAX_TOOL_RESULT)
        parsed = json.loads(text)  # 截断线内必须仍是合法 JSON
        self.assertEqual(parsed["frame_id"], "frame-test")
        # 完整结果落盘且可读
        full_path = Path(self.tmp.name) / "results" / "frame-test.json"
        self.assertTrue(full_path.is_file())
        full = json.loads(full_path.read_text(encoding="utf-8"))
        self.assertEqual(full["total"], 300)
        # 临时目录不在项目根下时回退为绝对路径引用，仅校验文件名可追溯
        self.assertIn("frame-test.json", result["full_result_ref"])

    def test_small_result_not_truncated(self):
        obs = make_observation(3)

        def fake_observe(**kwargs):
            contains = kwargs.get("contains")
            elements = [e for e in obs.elements if contains in e.text] if contains else obs.elements
            return Observation(
                frame_id=obs.frame_id, width=obs.width, height=obs.height,
                screenshot_ref=obs.screenshot_ref, elements=elements,
                total=obs.total, truncated=False, page_url="",
            )

        with mock.patch(OBSERVE_TARGET, side_effect=fake_observe):
            result = observe_tool.vision_observe(image_path="x.png", contains="按钮001")
        self.assertFalse(result["truncated"])
        self.assertEqual(result["returned"], 1)
        self.assertEqual(result["elements"][0]["element_id"], "e2")
        self.assertEqual(result["total"], 3)

    def test_page_url_passthrough(self):
        obs = make_observation(1)
        with mock.patch(OBSERVE_TARGET, return_value=obs) as p:
            result = observe_tool.vision_observe(page_url="https://example.test/")
        p.assert_called_once_with(
            image_path=None, page_url="https://example.test/",
            contains=None, region_px=None, limit=None, session="",
        )
        self.assertEqual(result["page_url"], "https://example.test/")


class TestVisionExtract(TempArtifactCase):
    def test_target_required(self):
        result = observe_tool.vision_extract(target="  ", image_path="x.png")
        self.assertEqual(result["error"], "capture_failed")

    def test_extract_matches(self):
        obs = make_observation(5)
        with mock.patch(OBSERVE_TARGET, return_value=obs):
            result = observe_tool.vision_extract(target="按钮001", image_path="x.png")
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["matches"][0]["element_id"], "e2")
        self.assertEqual(result["target"], "按钮001")
        self.assertTrue(result["full_result_ref"])

    def test_extract_no_match(self):
        obs = make_observation(3)
        with mock.patch(OBSERVE_TARGET, return_value=obs):
            result = observe_tool.vision_extract(target="不存在", image_path="x.png")
        self.assertEqual(result["matched"], 0)
        self.assertEqual(result["matches"], [])


if __name__ == "__main__":
    unittest.main()
