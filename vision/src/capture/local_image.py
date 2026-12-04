"""本地图片 Frame 构建：离线观察主路径（P2.3）。

校验存在性、后缀、空文件、大小上限与真实格式（magic bytes），
成功后返回 Frame（viewport 即图片尺寸、dpr=1、无滚动偏移）。
"""
from __future__ import annotations

from pathlib import Path

from ..runtime import VisionConfig, get_config
from .base import SUPPORTED_SUFFIXES, CaptureError, build_frame_from_bytes


def capture_local_image(image_path: str, config: VisionConfig | None = None):
    """从本地 PNG/JPEG 图片构建 Frame；失败抛 CaptureError(code=capture_failed)。"""
    cfg = config or get_config()
    path = Path(image_path)
    if not path.is_file():
        raise CaptureError(f"图片不存在: {path}")
    if path.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise CaptureError(f"不支持的图片后缀: {path.suffix}（仅 PNG/JPEG）")
    size = path.stat().st_size
    if size <= 0:
        raise CaptureError(f"图片为空: {path}")
    if size > cfg.max_image_bytes:
        raise CaptureError(f"图片过大: {size} 字节，超过上限 {cfg.max_image_bytes}")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise CaptureError(f"读取图片失败: {exc}") from exc
    return build_frame_from_bytes(data, image_path=str(path))
