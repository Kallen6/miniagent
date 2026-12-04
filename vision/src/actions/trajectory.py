"""平滑鼠标轨迹（P4.2）：分段三次贝塞尔 + 距离自适应时长 + 随机种子可复现。

- 时长 = clamp(0.25s + 距离/基准速度, 0.25s, 1.2s)；
- 控制点沿方向 1/3、2/3 处加垂直偏移（幅度与距离相关、有上限），末端小幅抖动；
- 同一 seed 输出完全一致；终点精确落在目标点（t=duration，无抖动）。
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

MIN_DURATION_S = 0.25
MAX_DURATION_S = 1.2
SPEED_CSS_PX_PER_S = 1400.0   # 基准速度：距离/速度 参与时长计算
STEP_INTERVAL_MS = 12         # 采样点间隔
MIN_STEPS = 8
MAX_JITTER_CSS = 1.5          # 中间点抖动上限（CSS 像素）
MAX_BOW_CSS = 80.0            # 轨迹弧度（垂直偏移）上限


@dataclass
class TrajectoryPoint:
    x: float
    y: float
    t_ms: float


def duration_for(distance_css: float) -> float:
    d = max(0.0, float(distance_css))
    return min(MAX_DURATION_S, max(MIN_DURATION_S, MIN_DURATION_S + d / SPEED_CSS_PX_PER_S))


def _cubic_bezier(p0, p1, p2, p3, t: float) -> tuple[float, float]:
    u = 1.0 - t
    a = u * u * u
    b = 3 * u * u * t
    c = 3 * u * t * t
    d = t * t * t
    return (
        a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
        a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1],
    )


def build_trajectory(
    start: tuple[float, float],
    end: tuple[float, float],
    seed: int | None = None,
) -> list[TrajectoryPoint]:
    """生成 start → end 的平滑轨迹；seed 相同则输出完全一致。"""
    rng = random.Random(seed)
    sx, sy = float(start[0]), float(start[1])
    ex, ey = float(end[0]), float(end[1])
    dx, dy = ex - sx, ey - sy
    distance = math.hypot(dx, dy)
    duration_s = duration_for(distance)
    duration_ms = duration_s * 1000.0

    # 垂直方向单位向量（决定弧度方向与大小）
    if distance > 1e-6:
        ux, uy = dx / distance, dy / distance
        px, py = -uy, ux
    else:
        ux, uy, px, py = 0.0, 0.0, 0.0, 0.0
    bow1 = rng.uniform(-1.0, 1.0) * min(MAX_BOW_CSS, distance * 0.25)
    bow2 = rng.uniform(-1.0, 1.0) * min(MAX_BOW_CSS, distance * 0.2)
    c1 = (sx + dx / 3.0 + px * bow1, sy + dy / 3.0 + py * bow1)
    c2 = (sx + dx * 2.0 / 3.0 + px * bow2, sy + dy * 2.0 / 3.0 + py * bow2)

    steps = max(MIN_STEPS, int(duration_ms / STEP_INTERVAL_MS))
    points: list[TrajectoryPoint] = []
    for i in range(steps):
        t = i / (steps - 1) if steps > 1 else 1.0
        x, y = _cubic_bezier((sx, sy), c1, c2, (ex, ey), t)
        if 0.0 < t < 1.0:
            x += rng.uniform(-MAX_JITTER_CSS, MAX_JITTER_CSS)
            y += rng.uniform(-MAX_JITTER_CSS, MAX_JITTER_CSS)
        points.append(TrajectoryPoint(x=x, y=y, t_ms=round(t * duration_ms, 1)))
    # 终点精确落在目标（无抖动）
    points[-1] = TrajectoryPoint(x=ex, y=ey, t_ms=round(duration_ms, 1))
    return points
