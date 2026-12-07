"""阶段 A（安全与并发加固）专项回归测试。

覆盖：
- A1：file:// 默认禁用/显式开启；CDP 端口归属选择（非本模块浏览器不复用）
- A2：get_tab 全程持锁；FrameStore session 命名空间隔离
- A3：mousePressed 后异常仍保证 mouseReleased
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from vision.src.actions import mouse as mouse_mod  # noqa: E402
from vision.src.capture import cdp_capture  # noqa: E402
from vision.src.capture.base import CaptureError  # noqa: E402
from vision.src.runtime import FrameStore  # noqa: E402
from vision.src.schemas import Element, Frame  # noqa: E402


class TestFileUrlGating(unittest.TestCase):
    def test_http_https_allowed(self):
        self.assertEqual(
            cdp_capture.validate_page_url("https://example.com"), "https://example.com")
        self.assertEqual(
            cdp_capture.validate_page_url("http://127.0.0.1:8000/"), "http://127.0.0.1:8000/")

    def test_file_rejected_by_default(self):
        with self.assertRaises(CaptureError) as ctx:
            cdp_capture.validate_page_url("file:///f:/miniagent/agent/.env")
        self.assertIn("VISION_ALLOW_FILE_URL", str(ctx.exception))

    def test_file_allowed_with_flag(self):
        url = "file:///f:/miniagent/vision/tests/pages/basic_controls.html"
        self.assertEqual(cdp_capture.validate_page_url(url, allow_file=True), url)

    def test_other_schemes_rejected(self):
        for bad in ("javascript:alert(1)", "data:text/html,x", "", "   "):
            with self.assertRaises(CaptureError):
                cdp_capture.validate_page_url(bad)


class TestPortOwnership(unittest.TestCase):
    def setUp(self):
        self.mgr = cdp_capture._CdpSessionManager()

    def test_free_port_used(self):
        with mock.patch.object(cdp_capture, "_port_alive", return_value=False):
            self.assertEqual(self.mgr._select_port(9335), 9335)

    def test_occupied_foreign_port_skipped(self):
        # 9335 被外部浏览器占用且非 owned → 自动换 9336
        with mock.patch.object(cdp_capture, "_port_alive", side_effect=lambda p, timeout=1.0: p == 9335):
            self.assertEqual(self.mgr._select_port(9335), 9336)

    def test_owned_port_reused(self):
        self.mgr._owned_ports.add(9335)
        with mock.patch.object(cdp_capture, "_port_alive", return_value=True):
            self.assertEqual(self.mgr._select_port(9335), 9335)

    def test_all_occupied_raises(self):
        with mock.patch.object(cdp_capture, "_port_alive", return_value=True):
            with self.assertRaises(CaptureError):
                self.mgr._select_port(9335)


class TestGetTabLocking(unittest.TestCase):
    def test_get_tab_holds_lock(self):
        mgr = cdp_capture._CdpSessionManager()
        seen = {}

        class _FakeTab:
            def __init__(self, url):
                self.url = url

            def wait_ready(self, timeout=15):
                return True

        class _FakeBrowser:
            def __init__(self):
                self.current = _FakeTab("https://a.test/")

        def fake_ensure(port, headless):
            seen["locked"] = mgr._lock._is_owned()  # RLock：已进入临界区
            return _FakeBrowser()

        with mock.patch.object(mgr, "_ensure_browser", side_effect=fake_ensure):
            tab = mgr.get_tab("https://a.test/", 9335, True)
        self.assertTrue(seen["locked"])
        self.assertEqual(tab.url, "https://a.test/")


def _frame(fid):
    return Frame(
        frame_id=fid, png_bytes=b"\x89PNG", image_path="", width=10, height=10,
        viewport={"width": 10, "height": 10}, dpr=1.0, scroll_x=0, scroll_y=0,
        page_url="https://a.test/", created_at=0.0,
    )


class TestFrameStoreSessionIsolation(unittest.TestCase):
    def setUp(self):
        self.store = FrameStore(capacity=10, ttl=600)
        self.el = Element(element_id="e1", text="登录", bbox_px=[0, 0, 4, 4], confidence=0.9)

    def test_session_frame_invisible_to_other_session(self):
        self.store.put(_frame("frame-a"), [self.el], session="task-a")
        _, r_self = self.store.lookup("frame-a", session="task-a")
        _, r_other = self.store.lookup("frame-a", session="task-b")
        _, r_none = self.store.lookup("frame-a")
        self.assertEqual((r_self, r_other, r_none), ("ok", "unknown", "unknown"))

    def test_global_frame_visible_to_any_session(self):
        self.store.put(_frame("frame-g"), [self.el])  # 全局帧（无 session）
        _, r_a = self.store.lookup("frame-g", session="task-a")
        _, r_b = self.store.lookup("frame-g", session="task-b")
        self.assertEqual((r_a, r_b), ("ok", "ok"))

    def test_get_element_respects_session(self):
        self.store.put(_frame("frame-e"), [self.el], session="task-a")
        _, _, r_ok = self.store.get_element("frame-e", "e1", session="task-a")
        _, _, r_cross = self.store.get_element("frame-e", "e1", session="task-b")
        self.assertEqual(r_ok, "ok")
        self.assertEqual(r_cross, "unknown")


class RecordingSession:
    """记录 CDP 调用的假会话。"""

    def __init__(self):
        self.calls = []

    def call(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))


class TestMouseReleaseGuarantee(unittest.TestCase):
    def test_release_sent_even_when_interrupted(self):
        session = RecordingSession()
        plan = mouse_mod.build_plan((100.0, 100.0), start_css=(0.0, 0.0), seed=1)

        real_sleep = mouse_mod.time.sleep

        def fake_sleep(seconds):
            if seconds == mouse_mod.RELEASE_DELAY_S:
                raise RuntimeError("中断模拟")  # press 之后、release 之前中断
            return real_sleep(0)

        with mock.patch.object(mouse_mod.time, "sleep", side_effect=fake_sleep):
            with self.assertRaises(RuntimeError):
                mouse_mod.dispatch_click(session, plan)
        types = [kwargs.get("type") for cmd, kwargs in session.calls
                 if cmd == "Input.dispatchMouseEvent"]
        self.assertIn("mousePressed", types)
        self.assertEqual(types[-1], "mouseReleased")  # 中断后仍补发 release

    def test_normal_flow_press_release_order(self):
        session = RecordingSession()
        plan = mouse_mod.build_plan((100.0, 100.0), start_css=(0.0, 0.0), seed=1)
        with mock.patch.object(mouse_mod.time, "sleep", return_value=None):
            mouse_mod.dispatch_click(session, plan)
        types = [kwargs.get("type") for cmd, kwargs in session.calls
                 if cmd == "Input.dispatchMouseEvent"]
        self.assertEqual(types[-2:], ["mousePressed", "mouseReleased"])


if __name__ == "__main__":
    unittest.main()
