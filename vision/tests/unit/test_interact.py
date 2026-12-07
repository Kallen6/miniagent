"""vision_click 工具单元测试（P4.6）：dry-run、陈旧帧拒绝、安全门、执行链（全 mock，无浏览器）。"""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

try:
    from PIL import Image, ImageDraw  # noqa: E402
    HAS_PIL = True
except ImportError:  # A3：未安装可选视觉依赖时跳过，而非 collection 失败
    Image = ImageDraw = None
    HAS_PIL = False

from agent.agent_tools import build_tools  # noqa: E402
from vision.src.actions import mouse as mouse_mod  # noqa: E402
from vision.src.capture import cdp_capture  # noqa: E402
from vision.src.runtime import FRAME_STORE, VisionConfig  # noqa: E402
from vision.src.schemas import (  # noqa: E402
    ERR_ACTION_DISABLED,
    ERR_CAPTURE_FAILED,
    ERR_ELEMENT_NOT_FOUND,
    ERR_FRAME_NOT_FOUND,
    ERR_STALE_FRAME,
    Element,
    Frame,
    VERIFICATION_PASSED,
)
from vision.src.tools import interact as interact_tool  # noqa: E402

PAGE_URL = "https://example.test/page"
BBOX = [100, 200, 180, 236]


def make_png_bytes(bg="#ffffff", patch=None):
    img = Image.new("RGB", (1280, 720), bg)
    if patch:
        x1, y1, x2, y2, color = patch
        ImageDraw.Draw(img).rectangle([x1, y1, x2, y2], fill=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def make_frame(fid="frame-click", page_url=PAGE_URL, png=None):
    return Frame(
        frame_id=fid,
        png_bytes=png or make_png_bytes(),
        image_path="",
        width=1280,
        height=720,
        viewport={"width": 1280, "height": 720},
        dpr=1.0,
        scroll_x=0,
        scroll_y=0,
        page_url=page_url,
        created_at=0.0,
    )


class FakeTab:
    def __init__(self, url):
        self.url = url
        self.session = mock.MagicMock()


class InteractCase(unittest.TestCase):
    """快照 FrameStore 与 interact._CFG；patch CDP 探查接口。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = VisionConfig(env={"VISION_ARTIFACT_DIR": self.tmp.name})
        self._orig_cfg = interact_tool._CFG
        interact_tool._CFG = self.cfg
        self._saved_entries = dict(FRAME_STORE._entries)
        self._saved_expired = dict(FRAME_STORE._expired)
        FRAME_STORE.clear()

    def tearDown(self):
        interact_tool._CFG = self._orig_cfg
        FRAME_STORE._entries.clear()
        FRAME_STORE._entries.update(self._saved_entries)
        FRAME_STORE._expired.clear()
        FRAME_STORE._expired.update(self._saved_expired)
        self.tmp.cleanup()

    def put_default_frame(self, fid="frame-click", page_url=PAGE_URL):
        frame = make_frame(fid=fid, page_url=page_url)
        element = Element(element_id="e1", text="登录", bbox_px=BBOX, confidence=0.99)
        FRAME_STORE.put(frame, [element])
        return frame, element

    def patch_tab(self, url):
        p = mock.patch("vision.src.capture.cdp_capture.peek_current_tab", return_value=FakeTab(url))
        p.start()
        self.addCleanup(p.stop)


@unittest.skipUnless(HAS_PIL, "PIL 未安装（可选视觉依赖）")
class TestLookupErrors(InteractCase):
    def test_frame_not_found(self):
        result = interact_tool.vision_click(frame_id="frame-404", element_id="e1")
        self.assertEqual(result["error"], ERR_FRAME_NOT_FOUND)

    def test_element_not_found(self):
        self.put_default_frame()
        result = interact_tool.vision_click(frame_id="frame-click", element_id="e404")
        self.assertEqual(result["error"], ERR_ELEMENT_NOT_FOUND)

    def test_stale_reason_mapping(self):
        err = interact_tool._error_for_lookup("expired", "frame-a", "e1")
        self.assertEqual(err["error"], ERR_STALE_FRAME)

    def test_local_image_frame_not_clickable(self):
        self.put_default_frame(page_url="")
        result = interact_tool.vision_click(frame_id="frame-click", element_id="e1")
        self.assertEqual(result["error"], ERR_CAPTURE_FAILED)
        self.assertIn("本地图片", result["message"])


@unittest.skipUnless(HAS_PIL, "PIL 未安装（可选视觉依赖）")
class TestSafetyGates(InteractCase):
    def test_actions_disabled_rejects_execution(self):
        self.put_default_frame()
        self.patch_tab(PAGE_URL)
        # DRY_RUN=0 且 ACTIONS_ENABLED=0 时，请求真实执行被拒
        with mock.patch.dict(os.environ, {"VISION_ACTIONS_ENABLED": "", "VISION_DRY_RUN": "0"}):
            result = interact_tool.vision_click(frame_id="frame-click", element_id="e1", dry_run=False)
        self.assertEqual(result["error"], ERR_ACTION_DISABLED)

    def test_stale_frame_when_page_moved(self):
        self.put_default_frame()
        self.patch_tab("https://other.test/page")
        with mock.patch.dict(os.environ, {"VISION_ACTIONS_ENABLED": "1", "VISION_DRY_RUN": "0"}):
            result = interact_tool.vision_click(frame_id="frame-click", element_id="e1", dry_run=False)
        self.assertEqual(result["error"], ERR_STALE_FRAME)


@unittest.skipUnless(HAS_PIL, "PIL 未安装（可选视觉依赖）")
class TestDryRun(InteractCase):
    def test_dry_run_returns_plan_without_events(self):
        self.put_default_frame()
        self.patch_tab(PAGE_URL)
        dispatched = []
        p = mock.patch.object(mouse_mod, "dispatch_click", side_effect=lambda s, pl: dispatched.append(pl))
        p.start()
        self.addCleanup(p.stop)
        with mock.patch.dict(os.environ, {"VISION_ACTIONS_ENABLED": "1"}):
            result = interact_tool.vision_click(frame_id="frame-click", element_id="e1", dry_run=True)
        self.assertFalse(result["executed"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["verification_status"], "unknown")
        self.assertEqual(result["target_css"], {"x": 140.0, "y": 218.0})
        self.assertIn("dry-run", result["message"])
        self.assertEqual(dispatched, [])  # dry-run 绝不发事件


@unittest.skipUnless(HAS_PIL, "PIL 未安装（可选视觉依赖）")
class TestExecute(InteractCase):
    def test_execute_success(self):
        frame, _ = self.put_default_frame()
        after = make_frame(fid="frame-after", png=make_png_bytes(patch=(110, 210, 170, 230, "#3366ff")))
        self.patch_tab(PAGE_URL)
        dispatched = []
        p1 = mock.patch.object(mouse_mod, "dispatch_click", side_effect=lambda s, pl: dispatched.append(pl))
        p1.start()
        self.addCleanup(p1.stop)
        p2 = mock.patch("vision.src.capture.cdp_capture.capture_cdp_page", return_value=after)
        p2.start()
        self.addCleanup(p2.stop)
        with mock.patch.dict(os.environ, {"VISION_ACTIONS_ENABLED": "1", "VISION_DRY_RUN": "0"}):
            result = interact_tool.vision_click(frame_id="frame-click", element_id="e1", dry_run=False)
        self.assertTrue(result["executed"])
        self.assertFalse(result["dry_run"])
        self.assertEqual(result["verification_status"], VERIFICATION_PASSED)
        self.assertIn("差异率", result["message"])
        self.assertTrue(result["new_frame_ref"].endswith("frame-after.png"))
        self.assertEqual(len(dispatched), 1)

    def test_config_dry_run_forces_plan(self):
        self.put_default_frame()
        self.patch_tab(PAGE_URL)
        # 配置层 dry_run=1 时，即使请求 dry_run=False 也只出计划
        with mock.patch.dict(os.environ, {"VISION_ACTIONS_ENABLED": "1", "VISION_DRY_RUN": "1"}):
            result = interact_tool.vision_click(frame_id="frame-click", element_id="e1", dry_run=False)
        self.assertTrue(result["dry_run"])
        self.assertFalse(result["executed"])


class TestRegistration(unittest.TestCase):
    def tearDown(self):
        build_tools._TOOL_SCHEMAS[:] = [
            s for s in build_tools._TOOL_SCHEMAS if s["function"]["name"] != "vision_click"
        ]
        build_tools._TOOL_REGISTRY.pop("vision_click", None)
        build_tools._TOOL_META.pop("vision_click", None)

    def test_click_registered_as_private_slow_tool(self):
        interact_tool.register()
        self.assertIn("vision_click", build_tools._TOOL_REGISTRY)
        meta = build_tools.get_tool_meta()["vision_click"]
        self.assertTrue(meta["slow"])
        self.assertFalse(meta["public"])
        public_names = [s["function"]["name"] for s in build_tools.get_tools(include_private=False)]
        self.assertNotIn("vision_click", public_names)


if __name__ == "__main__":
    unittest.main()
