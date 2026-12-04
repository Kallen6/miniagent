"""观察管线离线单元测试（P2.7）：假 OCR 引擎，不加载真实模型。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[0]))

from vision.src.capture.base import CaptureError  # noqa: E402
from vision.src.perception import ocr_engine, pipeline  # noqa: E402
from vision.src.runtime import FRAME_STORE, ModelMissingError, VisionConfig  # noqa: E402
from vision.src.schemas import ERR_OCR_FAILED, Element  # noqa: E402

from helpers import make_frame  # noqa: E402  tests/unit 下的公共工具

RECOGNIZE_TARGET = "vision.src.perception.ocr_engine.recognize"


def make_element(eid, text, bbox, conf=0.9):
    return Element(element_id=eid, text=text, bbox_px=bbox, confidence=conf)


FAKE_ELEMENTS = [
    make_element("e1", "登录", [100, 200, 180, 236]),
    make_element("e2", "搜索", [100, 260, 180, 296]),
    make_element("e3", "请输入用户名", [100, 320, 300, 356], 0.7),
    make_element("e4", "帮助中心", [100, 380, 172, 398]),
    make_element("e5", "本页用于视觉基准测试", [100, 520, 268, 540]),
]


class TempDirCase(unittest.TestCase):
    """为每个用例提供独立 artifact 目录，避免污染真实 artifacts。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = VisionConfig(env={"VISION_ARTIFACT_DIR": self.tmp.name})
        FRAME_STORE.clear()

    def tearDown(self):
        self.tmp.cleanup()
        FRAME_STORE.clear()


class TestFilterElements(unittest.TestCase):
    def test_contains_substring(self):
        selected = pipeline.filter_elements(FAKE_ELEMENTS, contains="搜索")
        self.assertEqual([e.element_id for e in selected], ["e2"])

    def test_contains_blank_means_no_filter(self):
        selected = pipeline.filter_elements(FAKE_ELEMENTS, contains="  ")
        self.assertEqual(len(selected), 5)

    def test_region_center_inside(self):
        # e1 中心 (140,218)、e2 (140,278) 在区域内；e3 中心 y=338 在区域外
        selected = pipeline.filter_elements(FAKE_ELEMENTS, region_px=[0, 150, 400, 310])
        self.assertEqual([e.element_id for e in selected], ["e1", "e2"])

    def test_region_no_match(self):
        selected = pipeline.filter_elements(FAKE_ELEMENTS, region_px=[900, 0, 1200, 100])
        self.assertEqual(selected, [])

    def test_combined_filters(self):
        selected = pipeline.filter_elements(
            FAKE_ELEMENTS, contains="帮助", region_px=[0, 0, 400, 720])
        self.assertEqual([e.element_id for e in selected], ["e4"])


class TestStandardizeResults(unittest.TestCase):
    def test_rec_boxes_path(self):
        results = [{
            "rec_texts": ["登录", "搜索"],
            "rec_scores": [0.98, 0.87],
            "rec_boxes": [[10, 20, 90, 56], [10, 60, 90, 96]],
        }]
        elements = ocr_engine.standardize_results(results)
        self.assertEqual(len(elements), 2)
        self.assertEqual(elements[0].element_id, "e1")
        self.assertEqual(elements[0].bbox_px, [10, 20, 90, 56])
        self.assertEqual(elements[0].center_px, [50, 38])
        self.assertAlmostEqual(elements[1].confidence, 0.87, places=3)

    def test_rec_polys_path(self):
        results = [{
            "rec_texts": ["帮助中心"],
            "rec_scores": [0.9],
            "rec_polys": [[[30, 40], [120, 40], [120, 70], [30, 70]]],
        }]
        elements = ocr_engine.standardize_results(results)
        self.assertEqual(elements[0].bbox_px, [30, 40, 120, 70])

    def test_empty_and_missing_scores(self):
        results = [{"rec_texts": [], "rec_scores": [], "rec_boxes": []}]
        self.assertEqual(ocr_engine.standardize_results(results), [])
        results = [{"rec_texts": ["无分数"], "rec_boxes": [[0, 0, 10, 10]]}]
        elements = ocr_engine.standardize_results(results)
        self.assertEqual(elements[0].confidence, 0.0)


class TestObserve(TempDirCase):
    def observe_with_fake(self, **kwargs):
        frame = make_frame(400, 720)
        with mock.patch(RECOGNIZE_TARGET, return_value=list(FAKE_ELEMENTS)):
            obs = pipeline.observe(frame=frame, config=self.cfg, **kwargs)
        return obs, frame

    def test_basic_observation(self):
        obs, frame = self.observe_with_fake()
        self.assertEqual(obs.frame_id, frame.frame_id)
        self.assertEqual(obs.total, 5)
        self.assertEqual(len(obs.elements), 5)
        self.assertFalse(obs.truncated)
        self.assertEqual(obs.coordinate_space, "screenshot_px")

    def test_contains(self):
        obs, _ = self.observe_with_fake(contains="登录")
        self.assertEqual(len(obs.elements), 1)
        self.assertEqual(obs.elements[0].text, "登录")
        self.assertEqual(obs.total, 5)

    def test_limit_truncation(self):
        obs, _ = self.observe_with_fake(limit=2)
        self.assertEqual(len(obs.elements), 2)
        self.assertTrue(obs.truncated)

    def test_default_limit_from_config(self):
        self.cfg = VisionConfig(env={
            "VISION_ARTIFACT_DIR": self.tmp.name,
            "VISION_MAX_ELEMENTS": "3",
        })
        obs, _ = self.observe_with_fake()
        self.assertEqual(len(obs.elements), 3)
        self.assertTrue(obs.truncated)

    def test_empty_ocr_result(self):
        frame = make_frame(400, 720)
        with mock.patch(RECOGNIZE_TARGET, return_value=[]):
            obs = pipeline.observe(frame=frame, config=self.cfg)
        self.assertEqual(obs.total, 0)
        self.assertEqual(obs.elements, [])
        self.assertFalse(obs.truncated)

    def test_framestore_registration(self):
        obs, _ = self.observe_with_fake()
        entry, reason = FRAME_STORE.lookup(obs.frame_id)
        self.assertEqual(reason, "ok")
        # 全部检测元素都登记（含被过滤掉的）
        self.assertEqual(len(entry.elements), 5)
        self.assertEqual(entry.elements["e3"].text, "请输入用户名")

    def test_screenshot_artifact_saved(self):
        obs, _ = self.observe_with_fake()
        artifact = Path(self.tmp.name) / "frames" / f"{obs.frame_id}.png"
        self.assertTrue(artifact.is_file())
        self.assertEqual(obs.screenshot_ref.replace("\\", "/").endswith(f"frames/{obs.frame_id}.png"), True)
        self.assertNotIn("base64", obs.screenshot_ref)

    def test_requires_frame_or_image(self):
        with self.assertRaises(CaptureError):
            pipeline.observe(config=self.cfg)

    def test_model_missing_propagates(self):
        frame = make_frame(400, 720)
        with mock.patch(RECOGNIZE_TARGET, side_effect=ModelMissingError("paddleocr 未安装")):
            with self.assertRaises(ModelMissingError):
                pipeline.observe(frame=frame, config=self.cfg)


class TestOcrEngineErrors(unittest.TestCase):
    def test_error_code(self):
        err = ocr_engine.OCRInferenceError("推理失败")
        self.assertEqual(err.code, ERR_OCR_FAILED)


if __name__ == "__main__":
    unittest.main()
