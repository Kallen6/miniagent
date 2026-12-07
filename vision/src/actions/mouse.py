"""CDP 鼠标输入后端（P4.3）：dry_run 只生成计划，不产生任何事件。

事件序列：逐点 Input.dispatchMouseEvent(mouseMoved) → mousePressed → mouseReleased。
真实派发时按轨迹时间轴推进（与轨迹总时长一致，上限 1.2s）。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from .trajectory import TrajectoryPoint, build_trajectory

logger = logging.getLogger("miniagent")

RELEASE_DELAY_S = 0.03  # 按下与释放之间的间隔


@dataclass
class ClickPlan:
    """一次点击的计划（dry-run 与真实执行共用）。"""

    target_css: tuple[float, float]
    start_css: tuple[float, float]
    points: list[TrajectoryPoint] = field(default_factory=list)
    duration_ms: float = 0.0
    note: str = ""

    def summary(self) -> str:
        return (
            f"目标 ({self.target_css[0]:.1f},{self.target_css[1]:.1f}) css，"
            f"轨迹 {len(self.points)} 点 / {self.duration_ms:.0f}ms"
        )


def build_plan(
    target_css: tuple[float, float],
    start_css: tuple[float, float] | None = None,
    seed: int | None = None,
) -> ClickPlan:
    """构建点击计划；start 缺省为视口中心（由调用方按 viewport 提供）。"""
    start = (float(start_css[0]), float(start_css[1])) if start_css else (0.0, 0.0)
    points = build_trajectory(start, target_css, seed=seed)
    return ClickPlan(
        target_css=(float(target_css[0]), float(target_css[1])),
        start_css=start,
        points=points,
        duration_ms=points[-1].t_ms if points else 0.0,
    )


def dispatch_click(session, plan: ClickPlan) -> None:
    """真实派发点击事件；dry-run 计划不允许进入本函数（由调用方保证）。"""
    if not plan.points:
        raise ValueError("ClickPlan 无轨迹点")
    started = time.monotonic()
    for point in plan.points:
        session.call(
            "Input.dispatchMouseEvent",
            type="mouseMoved",
            x=int(round(point.x)),
            y=int(round(point.y)),
        )
        # 按 12ms 间隔推进，贴近真实鼠标移动节奏
        target_elapsed = point.t_ms / 1000.0
        elapsed = time.monotonic() - started
        if target_elapsed > elapsed:
            time.sleep(target_elapsed - elapsed)
    tx, ty = plan.target_css
    session.call(
        "Input.dispatchMouseEvent", type="mousePressed",
        x=int(round(tx)), y=int(round(ty)), button="left", clickCount=1,
    )
    try:
        time.sleep(RELEASE_DELAY_S)
    finally:
        # A3：无论中间是否异常，都必须释放鼠标，避免页面残留按下状态
        session.call(
            "Input.dispatchMouseEvent", type="mouseReleased",
            x=int(round(tx)), y=int(round(ty)), button="left", clickCount=1,
        )
    logger.info("鼠标点击已派发 target=(%.1f,%.1f) points=%d",
                tx, ty, len(plan.points))
