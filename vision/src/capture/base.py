"""截图后端协议与 Frame 构建公共逻辑。

不依赖 Pillow：PNG/JPEG 尺寸直接从字节头解析；格式与大小校验在此统一执行，
供 local_image（离线主路径）与 cdp_capture（P2 后续）共用。
"""
from __future__ import annotations

import time

from ..schemas import ERR_CAPTURE_FAILED, Frame, new_frame_id

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
SUPPORTED_SUFFIXES = {".png", ".jpg", ".jpeg"}


class CaptureError(Exception):
    """截图/图片加载失败；code 供工具层映射错误码（当前均为 capture_failed）。"""

    def __init__(self, message: str, code: str = ERR_CAPTURE_FAILED):
        super().__init__(message)
        self.code = code


def sniff_format(data: bytes) -> str:
    if data.startswith(PNG_MAGIC):
        return "png"
    if data.startswith(JPEG_MAGIC):
        return "jpeg"
    raise CaptureError("不支持的图片格式（仅 PNG/JPEG）")


def png_size(data: bytes) -> tuple[int, int]:
    if len(data) < 24:
        raise CaptureError("PNG 数据不完整")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    if width <= 0 or height <= 0:
        raise CaptureError("PNG 尺寸非法")
    return width, height


def jpeg_size(data: bytes) -> tuple[int, int]:
    """扫描 JPEG 段标记直到 SOF0~SOF15（排除 DHT/JPG/DAC），读取宽高。"""
    i, n = 2, len(data)
    while i + 4 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker == 0xFF or marker == 0x01 or 0xD0 <= marker <= 0xD9:
            i += 2
            continue
        seg_len = int.from_bytes(data[i + 2:i + 4], "big")
        if seg_len < 2:
            raise CaptureError("JPEG 结构非法")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if i + 9 > n:
                raise CaptureError("JPEG 数据不完整")
            height = int.from_bytes(data[i + 5:i + 7], "big")
            width = int.from_bytes(data[i + 7:i + 9], "big")
            if width <= 0 or height <= 0:
                raise CaptureError("JPEG 尺寸非法")
            return width, height
        i += 2 + seg_len
    raise CaptureError("未找到 JPEG SOF 段（可能是不支持的 JPEG 变体）")


def image_size(data: bytes) -> tuple[int, int]:
    fmt = sniff_format(data)
    return png_size(data) if fmt == "png" else jpeg_size(data)


def build_frame_from_bytes(
    data: bytes,
    *,
    image_path: str = "",
    page_url: str = "",
    dpr: float = 1.0,
    viewport: dict | None = None,
    scroll_x: int = 0,
    scroll_y: int = 0,
) -> Frame:
    """从图片字节构建 Frame；本地图片 viewport 即图片尺寸，dpr=1。"""
    width, height = image_size(data)
    vp = dict(viewport) if viewport else {"width": width, "height": height}
    return Frame(
        frame_id=new_frame_id(),
        png_bytes=data,
        image_path=image_path,
        width=width,
        height=height,
        viewport=vp,
        dpr=float(dpr),
        scroll_x=int(scroll_x),
        scroll_y=int(scroll_y),
        page_url=page_url,
        created_at=time.time(),
    )
