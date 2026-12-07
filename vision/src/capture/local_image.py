"""本地图片 Frame 构建：离线观察主路径（P2.3）。

校验顺序（A1 安全边界）：
1. 路径白名单沙箱——仅允许 artifact_dir 与 VISION_ALLOWED_IMAGE_DIRS（分号分隔）
   下的图片，其余路径一律拒绝（含 ../ 逃逸、绝对路径越权）；
2. 存在性、后缀、空文件、大小上限；
3. 真实格式（magic bytes）。
"""
from __future__ import annotations

from pathlib import Path

from ..runtime import VisionConfig, get_config
from .base import SUPPORTED_SUFFIXES, CaptureError, build_frame_from_bytes


def _allowed_roots(cfg: VisionConfig) -> list[Path]:
    roots = [cfg.artifact_dir, *cfg.allowed_image_dirs]
    resolved = []
    for root in roots:
        try:
            resolved.append(Path(root).resolve())
        except OSError:
            continue
    return resolved


def check_image_path_allowed(image_path: str, cfg: VisionConfig) -> Path:
    """白名单校验：路径必须位于 artifact_dir 或 VISION_ALLOWED_IMAGE_DIRS 之内。"""
    try:
        resolved = Path(image_path).resolve()
    except OSError as exc:
        raise CaptureError(f"图片路径解析失败: {exc}") from exc
    for root in _allowed_roots(cfg):
        if resolved == root or root in resolved.parents:
            return resolved
    raise CaptureError(
        f"图片路径不在白名单内: {resolved}。"
        "仅允许 artifacts 目录或 VISION_ALLOWED_IMAGE_DIRS（分号分隔）下的图片"
    )


def capture_local_image(image_path: str, config: VisionConfig | None = None):
    """从本地 PNG/JPEG 图片构建 Frame；失败抛 CaptureError(code=capture_failed)。"""
    cfg = config or get_config()
    path = check_image_path_allowed(image_path, cfg)  # A1：先沙箱，避免存在性探测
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
