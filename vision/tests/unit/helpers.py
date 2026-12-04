"""测试公共工具：程序化 PNG 构造与 Frame 构建（供多个单测复用）。"""
import struct
import zlib

from vision.src.capture.base import build_frame_from_bytes


def make_png(width: int = 2, height: int = 3) -> bytes:
    """构造合法 PNG（RGB 8bit），不依赖外部 fixture。"""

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


def make_frame(width: int = 400, height: int = 120, fid: str | None = None):
    frame = build_frame_from_bytes(make_png(width, height))
    if fid:
        frame.frame_id = fid
    return frame
