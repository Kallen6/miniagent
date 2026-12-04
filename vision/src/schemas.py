"""视觉模块数据契约（MVP）。

契约约定见 vision/reference/2026-12-04-视觉MVP-计划.md 第 3.2 节：
- 坐标统一为原截图像素坐标系 screenshot_px，bbox_px = [x1, y1, x2, y2]；
- 序列化结果永不包含图片字节或 base64，完整图片以 screenshot_ref 引用；
- 工具层错误统一通过 error_result() 构造，错误码见下方常量。
"""
from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

# ---- 错误码 ----
ERR_MODEL_MISSING = "model_missing"
ERR_CAPTURE_FAILED = "capture_failed"
ERR_FRAME_NOT_FOUND = "frame_not_found"
ERR_ELEMENT_NOT_FOUND = "element_not_found"
ERR_STALE_FRAME = "stale_frame"
ERR_AMBIGUOUS_TARGET = "ambiguous_target"
ERR_OUT_OF_BOUNDS = "out_of_bounds"
ERR_ACTION_DISABLED = "action_disabled"
ERR_OCR_FAILED = "ocr_failed"
ERR_INTERNAL = "internal_error"

# ---- 动作验证状态 ----
VERIFICATION_PASSED = "passed"
VERIFICATION_FAILED = "failed"
VERIFICATION_UNKNOWN = "unknown"


def new_frame_id() -> str:
    """生成全局唯一的 frame_id。"""
    return f"frame-{uuid.uuid4().hex[:12]}"


def error_result(code: str, message: str, **extra: Any) -> dict:
    """工具层统一错误结构；LLM 可据此修正后重试。"""
    return {"error": code, "message": message, **extra}


@dataclass
class Frame:
    """一次截图及其坐标元数据。png_bytes 只在内存中流转，不参与序列化。"""

    frame_id: str
    png_bytes: bytes
    image_path: str
    width: int
    height: int
    viewport: dict          # CSS 像素 {"width": int, "height": int}
    dpr: float              # 设备像素比（screenshot_px = css_px * dpr）
    scroll_x: int
    scroll_y: int
    page_url: str
    created_at: float

    def to_dict(self) -> dict:
        return {
            "frame_id": self.frame_id,
            "image_path": self.image_path,
            "width": self.width,
            "height": self.height,
            "viewport": dict(self.viewport),
            "dpr": self.dpr,
            "scroll_x": self.scroll_x,
            "scroll_y": self.scroll_y,
            "page_url": self.page_url,
            "created_at": self.created_at,
            "png_bytes_len": len(self.png_bytes),
        }


@dataclass
class Element:
    """观察到的页面元素。MVP 阶段 kind 仅支持 text（OCR 来源）。"""

    element_id: str
    text: str
    bbox_px: list           # [x1, y1, x2, y2]，原截图像素坐标
    confidence: float
    kind: str = "text"
    source: str = "ocr"

    @property
    def center_px(self) -> list[int]:
        x1, y1, x2, y2 = self.bbox_px
        return [(x1 + x2) // 2, (y1 + y2) // 2]

    def to_dict(self) -> dict:
        return {
            "element_id": self.element_id,
            "kind": self.kind,
            "text": self.text,
            "bbox_px": list(self.bbox_px),
            "center_px": self.center_px,
            "confidence": round(float(self.confidence), 4),
            "source": self.source,
        }


@dataclass
class Observation:
    """一次观察的完整结构化结果。"""

    frame_id: str
    width: int
    height: int
    screenshot_ref: str     # 截图产物引用（相对路径），不入对话正文
    elements: list          # list[Element]，过滤/截断后的返回列表
    total: int              # 过滤前的元素总数
    truncated: bool = False
    coordinate_space: str = "screenshot_px"
    page_url: str = ""      # 页面来源（本地图片为空）；P4 点击回溯页面用

    def to_dict(self) -> dict:
        return {
            "frame_id": self.frame_id,
            "coordinate_space": self.coordinate_space,
            "width": self.width,
            "height": self.height,
            "screenshot_ref": self.screenshot_ref,
            "elements": [e.to_dict() for e in self.elements],
            "returned": len(self.elements),
            "total": self.total,
            "truncated": self.truncated,
            "page_url": self.page_url,
        }


@dataclass
class ActionResult:
    """动作（点击等）执行与验证结果。"""

    frame_id: str
    element_id: str
    requested_action: str
    executed: bool
    dry_run: bool
    verification_status: str    # passed / failed / unknown
    message: str = ""
    new_frame_ref: str = ""

    def to_dict(self) -> dict:
        return asdict(self)
