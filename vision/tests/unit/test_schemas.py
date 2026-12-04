"""schemas 数据契约离线单元测试（P2.7 一部分）。"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from vision.src.schemas import (  # noqa: E402
    ERR_CAPTURE_FAILED,
    ERR_STALE_FRAME,
    ActionResult,
    Element,
    Frame,
    Observation,
    VERIFICATION_PASSED,
    VERIFICATION_UNKNOWN,
    error_result,
    new_frame_id,
)


def make_element(eid="e1", text="登录"):
    return Element(
        element_id=eid,
        text=text,
        bbox_px=[100, 200, 180, 236],
        confidence=0.98,
    )


def make_frame(fid="frame-test"):
    return Frame(
        frame_id=fid,
        png_bytes=b"\x89PNG-data",
        image_path="artifacts/f.png",
        width=1280,
        height=720,
        viewport={"width": 1280, "height": 720},
        dpr=1.0,
        scroll_x=0,
        scroll_y=10,
        page_url="https://example.test/page",
        created_at=1700000000.0,
    )


class TestElement(unittest.TestCase):
    def test_center_px(self):
        self.assertEqual(make_element().center_px, [140, 218])

    def test_to_dict_no_base64_fields(self):
        d = make_element().to_dict()
        self.assertEqual(d["element_id"], "e1")
        self.assertEqual(d["bbox_px"], [100, 200, 180, 236])
        self.assertEqual(d["center_px"], [140, 218])
        self.assertEqual(d["source"], "ocr")
        self.assertEqual(d["kind"], "text")
        json.dumps(d)  # 必须可直接 JSON 化


class TestFrame(unittest.TestCase):
    def test_to_dict_excludes_png_bytes(self):
        d = make_frame().to_dict()
        self.assertNotIn("png_bytes", d)
        self.assertEqual(d["png_bytes_len"], len(b"\x89PNG-data"))
        self.assertEqual(d["scroll_y"], 10)
        self.assertEqual(d["dpr"], 1.0)
        json.dumps(d)

    def test_frame_id_unique(self):
        self.assertTrue(new_frame_id().startswith("frame-"))
        self.assertNotEqual(new_frame_id(), new_frame_id())


class TestObservation(unittest.TestCase):
    def test_to_dict_counts_and_truncation(self):
        elements = [make_element(f"e{i}") for i in range(3)]
        obs = Observation(
            frame_id="frame-x",
            width=1280,
            height=720,
            screenshot_ref="artifacts/frame-x.png",
            elements=elements[:2],
            total=3,
            truncated=True,
        )
        d = obs.to_dict()
        self.assertEqual(d["returned"], 2)
        self.assertEqual(d["total"], 3)
        self.assertTrue(d["truncated"])
        self.assertEqual(d["coordinate_space"], "screenshot_px")
        self.assertEqual(len(d["elements"]), 2)
        self.assertEqual(d["elements"][0]["element_id"], "e0")
        json.dumps(d)


class TestActionResult(unittest.TestCase):
    def test_to_dict_roundtrip(self):
        result = ActionResult(
            frame_id="frame-x",
            element_id="e1",
            requested_action="click",
            executed=False,
            dry_run=True,
            verification_status=VERIFICATION_UNKNOWN,
            message="dry-run 轨迹计划",
        )
        d = result.to_dict()
        self.assertEqual(d["verification_status"], "unknown")
        self.assertTrue(d["dry_run"])
        self.assertFalse(d["executed"])
        json.dumps(d)

    def test_verification_constants(self):
        self.assertEqual(VERIFICATION_PASSED, "passed")


class TestErrorResult(unittest.TestCase):
    def test_structure_with_extra(self):
        d = error_result(ERR_STALE_FRAME, "帧已过期", frame_id="frame-x")
        self.assertEqual(d["error"], ERR_STALE_FRAME)
        self.assertIn("message", d)
        self.assertEqual(d["frame_id"], "frame-x")

    def test_error_code_constants(self):
        self.assertEqual(ERR_CAPTURE_FAILED, "capture_failed")


if __name__ == "__main__":
    unittest.main()
