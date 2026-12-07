"""本地图片截图源离线单元测试（P2.3）。"""
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from vision.src.capture.base import (  # noqa: E402
    CaptureError,
    image_size,
    jpeg_size,
    png_size,
)
from vision.src.capture.local_image import capture_local_image  # noqa: E402
from vision.src.runtime import VisionConfig  # noqa: E402
from vision.src.schemas import ERR_CAPTURE_FAILED  # noqa: E402


def make_png(width=2, height=3):
    """程序化构造合法 PNG（RGB 8bit），避免外部 fixture。"""

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x40\x40\x40" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


class TestImageSize(unittest.TestCase):
    def test_png_size(self):
        self.assertEqual(png_size(make_png(2, 3)), (2, 3))
        self.assertEqual(png_size(make_png(1280, 720)), (1280, 720))

    def test_png_invalid(self):
        with self.assertRaises(CaptureError):
            png_size(b"\x89PNG\r\n\x1a\nshort")

    def test_jpeg_size_minimal(self):
        # 程序化构造最小 JPEG 头：SOI + APP0 + SOF0 + EOI
        def seg(marker: int, payload: bytes) -> bytes:
            return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload

        sof0 = seg(0xC0, struct.pack(">BHHB", 8, 4, 2, 3))
        data = b"\xff\xd8" + seg(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00") + sof0 + b"\xff\xd9"
        self.assertEqual(jpeg_size(data), (2, 4))

    def test_jpeg_no_sof(self):
        with self.assertRaises(CaptureError):
            jpeg_size(b"\xff\xd8" + struct.pack(">H", 4) + b"\x00\x00" + b"\xff\xd9")

    def test_unknown_format(self):
        with self.assertRaises(CaptureError):
            image_size(b"GIF89axxxx")


class TestCaptureLocalImage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.png_path = self.dir / "shot.png"
        self.png_path.write_bytes(make_png(4, 5))
        # A1：测试目录加入白名单（artifact_dir 用独立子目录避免污染真实 artifacts）
        self.cfg = VisionConfig(env={
            "VISION_ALLOWED_IMAGE_DIRS": str(self.dir),
            "VISION_ARTIFACT_DIR": str(self.dir / "artifacts"),
        })

    def tearDown(self):
        self.tmp.cleanup()

    def test_capture_ok(self):
        frame = capture_local_image(str(self.png_path), config=self.cfg)
        self.assertEqual(frame.width, 4)
        self.assertEqual(frame.height, 5)
        self.assertEqual(frame.viewport, {"width": 4, "height": 5})
        self.assertEqual(frame.dpr, 1.0)
        self.assertEqual(frame.scroll_x, 0)
        self.assertEqual(frame.page_url, "")
        self.assertTrue(frame.image_path.endswith("shot.png"))
        self.assertTrue(frame.frame_id.startswith("frame-"))

    def test_missing_file(self):
        with self.assertRaises(CaptureError) as ctx:
            capture_local_image(str(self.dir / "nope.png"), config=self.cfg)
        self.assertEqual(ctx.exception.code, ERR_CAPTURE_FAILED)

    def test_unsupported_suffix(self):
        p = self.dir / "shot.bmp"
        p.write_bytes(b"BMxx")
        with self.assertRaises(CaptureError) as ctx:
            capture_local_image(str(p), config=self.cfg)
        self.assertEqual(ctx.exception.code, ERR_CAPTURE_FAILED)

    def test_bad_magic_bytes(self):
        p = self.dir / "fake.png"
        p.write_bytes(b"not-a-png-at-all-but-long-enough")
        with self.assertRaises(CaptureError) as ctx:
            capture_local_image(str(p), config=self.cfg)
        self.assertEqual(ctx.exception.code, ERR_CAPTURE_FAILED)

    def test_oversize(self):
        cfg = VisionConfig(env={
            "VISION_MAX_IMAGE_BYTES": "4",
            "VISION_ALLOWED_IMAGE_DIRS": str(self.dir),
        })
        with self.assertRaises(CaptureError) as ctx:
            capture_local_image(str(self.png_path), config=cfg)
        self.assertEqual(ctx.exception.code, ERR_CAPTURE_FAILED)

    def test_jpeg_accepted(self):
        def seg(marker: int, payload: bytes) -> bytes:
            return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload

        sof0 = seg(0xC0, struct.pack(">BHHB", 8, 6, 8, 3))
        data = b"\xff\xd8" + sof0 + b"\xff\xd9"
        p = self.dir / "shot.jpg"
        p.write_bytes(data)
        frame = capture_local_image(str(p), config=self.cfg)
        self.assertEqual((frame.width, frame.height), (8, 6))

    def test_whitelist_rejects_outside_path(self):
        # A1：白名单外路径即使不存在也应被沙箱拦截（先于存在性检查）
        outside = self.dir.parent / "outside_a1_test.png"
        with self.assertRaises(CaptureError) as ctx:
            capture_local_image(str(outside), config=self.cfg)
        self.assertEqual(ctx.exception.code, ERR_CAPTURE_FAILED)
        self.assertIn("白名单", str(ctx.exception))

    def test_artifact_dir_always_allowed(self):
        # A1：artifact_dir 无需配置即允许
        art = Path(self.cfg.artifact_dir)
        art.mkdir(parents=True, exist_ok=True)
        p = art / "ok.png"
        p.write_bytes(make_png(2, 2))
        frame = capture_local_image(str(p), config=self.cfg)
        self.assertEqual(frame.width, 2)


if __name__ == "__main__":
    unittest.main()
