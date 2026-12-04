"""坐标换算与视口判定单元测试（P4.6）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from vision.src.actions.coordinates import (  # noqa: E402
    bbox_center_px,
    out_of_bounds_error,
    resolve_click_target,
    to_css,
)
from vision.src.schemas import ERR_OUT_OF_BOUNDS  # noqa: E402

VIEWPORT = {"width": 1280, "height": 720}


class TestConversions(unittest.TestCase):
    def test_bbox_center(self):
        self.assertEqual(bbox_center_px([100, 200, 180, 236]), (140.0, 218.0))

    def test_to_css(self):
        self.assertEqual(to_css(256, 2.0), 128.0)
        self.assertEqual(to_css(140, 1.0), 140.0)
        self.assertEqual(to_css(100, 0.0), 100.0)  # 非法 dpr 回退原值


class TestResolveClickTarget(unittest.TestCase):
    def test_in_viewport_dpr1(self):
        t = resolve_click_target([100, 200, 180, 236], 1.0, VIEWPORT)
        self.assertTrue(t.in_viewport)
        self.assertEqual((t.css_x, t.css_y), (140.0, 218.0))
        self.assertIsNone(t.scroll_hint)

    def test_in_viewport_dpr2(self):
        # dpr=2 时截图像素坐标是 CSS 的两倍
        t = resolve_click_target([200, 400, 360, 472], 2.0, VIEWPORT)
        self.assertTrue(t.in_viewport)
        self.assertEqual((t.css_x, t.css_y), (140.0, 218.0))

    def test_out_of_viewport_right(self):
        t = resolve_click_target([2560, 200, 2700, 236], 2.0, VIEWPORT)
        self.assertFalse(t.in_viewport)
        dx, dy = t.scroll_hint
        self.assertGreater(dx, 0)
        self.assertEqual(dy, 0.0)

    def test_out_of_viewport_below(self):
        t = resolve_click_target([100, 1500, 260, 1540], 1.0, VIEWPORT)
        self.assertFalse(t.in_viewport)
        dx, dy = t.scroll_hint
        self.assertEqual(dx, 0.0)
        self.assertGreater(dy, 0)

    def test_error_payload(self):
        t = resolve_click_target([100, 1500, 260, 1540], 1.0, VIEWPORT)
        err = out_of_bounds_error(t)
        self.assertEqual(err["error"], ERR_OUT_OF_BOUNDS)
        self.assertIn("scroll_hint", err)
        self.assertGreater(err["scroll_hint"]["dy"], 0)


if __name__ == "__main__":
    unittest.main()
