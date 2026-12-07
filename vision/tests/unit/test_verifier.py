"""动作验证器单元测试（P4.6）：用 PIL 构造前后截图，无需浏览器。"""
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

try:
    from PIL import Image, ImageDraw  # noqa: E402  paddleocr 依赖，随 requirements-vision 安装
    HAS_PIL = True
except ImportError:  # A3：未安装可选视觉依赖时跳过，而非 collection 失败
    Image = ImageDraw = None
    HAS_PIL = False

from vision.src.actions.verifier import verify_click  # noqa: E402
from vision.src.schemas import (  # noqa: E402
    VERIFICATION_PASSED,
    VERIFICATION_UNKNOWN,
)


def make_frame(png_bytes, page_url="https://example.test/", width=200, height=100, fid="frame-x"):
    from vision.src.schemas import Frame
    return Frame(
        frame_id=fid,
        png_bytes=png_bytes,
        image_path="",
        width=width,
        height=height,
        viewport={"width": width, "height": height},
        dpr=1.0,
        scroll_x=0,
        scroll_y=0,
        page_url=page_url,
        created_at=0.0,
    )


def render_png(bg="#ffffff", patch=None):
    """生成 200x100 PNG；patch=(x1,y1,x2,y2,color) 时在该区域画实心矩形。"""
    img = Image.new("RGB", (200, 100), bg)
    if patch:
        x1, y1, x2, y2, color = patch
        ImageDraw.Draw(img).rectangle([x1, y1, x2, y2], fill=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


BBOX = [50, 30, 150, 70]


@unittest.skipUnless(HAS_PIL, "PIL 未安装（可选视觉依赖）")
class TestVerifyClick(unittest.TestCase):
    def test_no_change_unknown(self):
        before = make_frame(render_png())
        after = make_frame(render_png())
        status, msg, ratio = verify_click(before, after, BBOX)
        self.assertEqual(status, VERIFICATION_UNKNOWN)
        self.assertEqual(ratio, 0.0)

    def test_region_change_passed(self):
        before = make_frame(render_png())
        after = make_frame(render_png(patch=(60, 40, 140, 60, "#3366ff")))
        status, _, _ = verify_click(before, after, BBOX)
        self.assertEqual(status, VERIFICATION_PASSED)

    def test_url_change_passed(self):
        before = make_frame(render_png(), page_url="https://a.test/")
        after = make_frame(render_png(), page_url="https://b.test/")
        status, msg, _ = verify_click(before, after, BBOX)
        self.assertEqual(status, VERIFICATION_PASSED)
        self.assertIn("导航", msg)

    def test_size_mismatch_unknown(self):
        before = make_frame(render_png())
        img = Image.new("RGB", (300, 100), "#ffffff")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        after = make_frame(buf.getvalue(), width=300)
        status, _, ratio = verify_click(before, after, BBOX)
        self.assertEqual(status, VERIFICATION_UNKNOWN)
        self.assertEqual(ratio, 0.0)

    def test_bbox_clipped_out_of_image(self):
        before = make_frame(render_png())
        after = make_frame(render_png())  # 页面无任何变化
        status, _, ratio = verify_click(before, after, [5000, 5000, 5100, 5100])
        self.assertEqual(status, VERIFICATION_UNKNOWN)  # 裁剪后空区域 + 页面无变化
        self.assertEqual(ratio, 0.0)


if __name__ == "__main__":
    unittest.main()
