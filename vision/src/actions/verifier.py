"""动作后验证（P4.4）：点击后重截图，对比页面级/目标区域像素差异。

判定规则：
- 页面 URL 变化（导航）→ passed；
- 截图尺寸/DPR 变化 → unknown（无法可靠对比）；
- 页面级差异率 或 目标区域差异率 > 阈值 → passed；
- 否则 → unknown（输入事件已发送但未见可见变化，不能断言成功/失败）。

阈值默认 0.001（0.1%）：测试页按钮点击会改背景色（远超阈值），
输入框聚焦仅改自身底色/描边（落在目标区域差异中）。
"""
from __future__ import annotations

import logging

from ..schemas import VERIFICATION_PASSED, VERIFICATION_UNKNOWN

logger = logging.getLogger("miniagent")

DEFAULT_DIFF_THRESHOLD = 0.001


def _decode(image_bytes: bytes):
    import cv2
    import numpy as np
    arr = np.frombuffer(image_bytes, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("图片解码失败")
    return img


def _clip_bbox(bbox_px: list, width: int, height: int) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = (int(v) for v in bbox_px)
    return (
        max(0, min(x1, width - 1)),
        max(0, min(y1, height - 1)),
        max(1, min(x2, width)),
        max(1, min(y2, height)),
    )


def _diff_ratio(before, after, bbox: tuple[int, int, int, int] | None = None) -> float:
    import cv2
    if bbox is None:
        b_img, a_img = before, after
    else:
        x1, y1, x2, y2 = bbox
        b_img = before[y1:y2, x1:x2]
        a_img = after[y1:y2, x1:x2]
    if b_img.size == 0 or a_img.size == 0:
        return 0.0
    diff = cv2.absdiff(b_img, a_img)
    return float(diff.mean()) / 255.0


def verify_click(
    before_frame,
    after_frame,
    bbox_px: list,
    threshold: float = DEFAULT_DIFF_THRESHOLD,
) -> tuple[str, str, float]:
    """对比点击前后截图，返回 (verification_status, message, page_diff_ratio)。"""
    if before_frame.page_url != after_frame.page_url:
        return VERIFICATION_PASSED, "页面已导航到新地址", 1.0
    if (before_frame.width, before_frame.height) != (after_frame.width, after_frame.height):
        return VERIFICATION_UNKNOWN, "前后截图尺寸不一致，无法可靠对比", 0.0

    before = _decode(before_frame.png_bytes)
    after = _decode(after_frame.png_bytes)
    page_ratio = _diff_ratio(before, after)
    bbox = _clip_bbox(bbox_px, before_frame.width, before_frame.height)
    region_ratio = _diff_ratio(before, after, bbox)
    logger.info("verify diff page=%.5f region=%.5f threshold=%.4f",
                page_ratio, region_ratio, threshold)
    if page_ratio > threshold or region_ratio > threshold:
        return VERIFICATION_PASSED, f"页面已发生变化(page={page_ratio:.4f}, region={region_ratio:.4f})", page_ratio
    return VERIFICATION_UNKNOWN, f"未见可见变化(page={page_ratio:.4f}, region={region_ratio:.4f})，不能确认点击效果", page_ratio
