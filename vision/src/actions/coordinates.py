"""坐标换算与视口判定（P4.1）。

坐标约定（schemas.py）：
- bbox_px 为原截图像素坐标（screenshot_px）；
- CDP Input.dispatchMouseEvent 使用 CSS 像素（视口坐标）；
- 截图为视口截图（captureBeyondViewport=False）时：css_px = screenshot_px / dpr。
"""
from __future__ import annotations

from dataclasses import dataclass

from ..schemas import ERR_OUT_OF_BOUNDS, error_result

# 视口边缘安全边距（CSS 像素）：目标点距边缘小于该值视为可能被裁切
EDGE_MARGIN_CSS = 2.0


@dataclass
class ClickTarget:
    """点击目标的 CSS 坐标与视口判定结果。"""

    css_x: float
    css_y: float
    bbox_css: tuple[float, float, float, float]
    in_viewport: bool
    scroll_hint: tuple[float, float] | None = None  # (dx, dy)：越界时建议滚动的 CSS 像素量


def bbox_center_px(bbox_px: list) -> tuple[float, float]:
    x1, y1, x2, y2 = (float(v) for v in bbox_px)
    return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)


def to_css(screenshot_px: float, dpr: float) -> float:
    if dpr <= 0:
        return screenshot_px
    return screenshot_px / dpr


def resolve_click_target(bbox_px: list, dpr: float, viewport: dict) -> ClickTarget:
    """把元素 bbox 换算为 CSS 点击点并判定是否在视口内。

    越界时给出滚动建议（把目标点移到视口中心的滚动量，正=向右/向下）。
    """
    cx, cy = bbox_center_px(bbox_px)
    css_x = to_css(cx, dpr)
    css_y = to_css(cy, dpr)
    x1 = to_css(float(bbox_px[0]), dpr)
    y1 = to_css(float(bbox_px[1]), dpr)
    x2 = to_css(float(bbox_px[2]), dpr)
    y2 = to_css(float(bbox_px[3]), dpr)

    vw = float(viewport.get("width") or 0)
    vh = float(viewport.get("height") or 0)
    in_viewport = (
        vw > 0 and vh > 0
        and EDGE_MARGIN_CSS <= css_x <= vw - EDGE_MARGIN_CSS
        and EDGE_MARGIN_CSS <= css_y <= vh - EDGE_MARGIN_CSS
    )
    scroll_hint = None
    if not in_viewport and vw > 0 and vh > 0:
        dx = max(0.0, css_x - vw / 2.0) if css_x > vw else min(0.0, css_x - vw / 2.0) if css_x < 0 else 0.0
        dy = max(0.0, css_y - vh / 2.0) if css_y > vh else min(0.0, css_y - vh / 2.0) if css_y < 0 else 0.0
        scroll_hint = (round(dx, 1), round(dy, 1))
    return ClickTarget(
        css_x=css_x, css_y=css_y,
        bbox_css=(x1, y1, x2, y2),
        in_viewport=in_viewport,
        scroll_hint=scroll_hint,
    )


def out_of_bounds_error(target: ClickTarget) -> dict:
    """越界时的结构化错误（含滚动建议，Agent 可滚动后重新观察）。"""
    dx, dy = target.scroll_hint or (0.0, 0.0)
    return error_result(
        ERR_OUT_OF_BOUNDS,
        f"目标中心 css=({target.css_x:.0f},{target.css_y:.0f}) 不在视口内，"
        f"建议滚动 dx={dx} dy={dy} 后重新观察（window.scrollBy）",
        scroll_hint={"dx": dx, "dy": dy},
        target_css={"x": target.css_x, "y": target.css_y},
    )
