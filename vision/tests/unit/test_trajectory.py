"""鼠标轨迹单元测试（P4.6）：确定性、终点精确、时长边界。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from vision.src.actions.trajectory import (  # noqa: E402
    MAX_DURATION_S,
    MIN_DURATION_S,
    build_trajectory,
    duration_for,
)


class TestTrajectory(unittest.TestCase):
    def test_deterministic_with_seed(self):
        a = build_trajectory((0, 0), (600, 400), seed=42)
        b = build_trajectory((0, 0), (600, 400), seed=42)
        self.assertEqual([(p.x, p.y, p.t_ms) for p in a], [(p.x, p.y, p.t_ms) for p in b])

    def test_different_seeds_differ(self):
        a = build_trajectory((0, 0), (600, 400), seed=1)
        b = build_trajectory((0, 0), (600, 400), seed=2)
        self.assertNotEqual(
            [(p.x, p.y) for p in a], [(p.x, p.y) for p in b],
        )

    def test_endpoint_exact(self):
        pts = build_trajectory((10, 20), (800, 600), seed=7)
        last = pts[-1]
        self.assertEqual((last.x, last.y), (800.0, 600.0))
        self.assertEqual(last.t_ms, round(pts[-1].t_ms, 1))

    def test_duration_bounds_and_monotonic(self):
        for dist_end in ((10, 10), (3000, 2000), (0, 0)):
            pts = build_trajectory((0, 0), dist_end, seed=3)
            duration = pts[-1].t_ms
            self.assertGreaterEqual(duration, MIN_DURATION_S * 1000 - 0.2)
            self.assertLessEqual(duration, MAX_DURATION_S * 1000 + 0.2)
            ts = [p.t_ms for p in pts]
            self.assertEqual(ts, sorted(ts))  # 时间单调不减
            self.assertGreaterEqual(len(pts), 8)  # 最少采样点

    def test_duration_for(self):
        self.assertEqual(duration_for(0), MIN_DURATION_S)
        self.assertEqual(duration_for(10**9), MAX_DURATION_S)
        self.assertAlmostEqual(duration_for(1050), 1.0, places=6)   # 0.25 + 1050/1400 = 1.0s
        self.assertEqual(duration_for(1400), MAX_DURATION_S)        # 触顶 1.2s


if __name__ == "__main__":
    unittest.main()
