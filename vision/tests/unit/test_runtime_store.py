"""runtime 配置与 FrameStore 离线单元测试（P2.7 一部分）。"""
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from vision.src.runtime import (  # noqa: E402
    DEFAULT_FRAME_CAPACITY,
    DEFAULT_FRAME_TTL,
    VisionConfig,
    FrameStore,
)
from vision.src.schemas import Frame, new_frame_id  # noqa: E402


def make_frame(fid=None, width=100, height=50):
    return Frame(
        frame_id=fid or new_frame_id(),
        png_bytes=b"\x89PNG",
        image_path="",
        width=width,
        height=height,
        viewport={"width": width, "height": height},
        dpr=1.0,
        scroll_x=0,
        scroll_y=0,
        page_url="https://example.test/",
        created_at=0.0,
    )


def make_element(eid="e1"):
    from vision.src.schemas import Element
    return Element(element_id=eid, text="登录", bbox_px=[0, 0, 10, 10], confidence=0.9)


class TestVisionConfig(unittest.TestCase):
    def test_defaults(self):
        cfg = VisionConfig(env={})
        self.assertFalse(cfg.tools_enabled)
        self.assertTrue(cfg.dry_run)  # 默认 dry-run
        self.assertFalse(cfg.actions_enabled)
        self.assertEqual(cfg.ocr_lang, "ch")
        self.assertEqual(cfg.ocr_variant, "mobile")  # MVP 默认轻量模型
        self.assertEqual(cfg.max_elements, 80)
        self.assertEqual(cfg.observe_timeout, 120.0)
        self.assertTrue(str(cfg.model_dir).endswith("models"))
        self.assertTrue(str(cfg.artifact_dir).endswith("artifacts"))

    def test_env_overrides(self):
        cfg = VisionConfig(env={
            "VISION_TOOLS_ENABLED": "1",
            "VISION_OCR_LANG": "en",
            "VISION_MAX_ELEMENTS": "40",
            "VISION_OBSERVE_TIMEOUT": "60",
            "VISION_DRY_RUN": "false",
            "VISION_ACTIONS_ENABLED": "yes",
        })
        self.assertTrue(cfg.tools_enabled)
        self.assertEqual(cfg.ocr_lang, "en")
        self.assertEqual(cfg.max_elements, 40)
        self.assertEqual(cfg.observe_timeout, 60.0)
        self.assertFalse(cfg.dry_run)
        self.assertTrue(cfg.actions_enabled)

    def test_invalid_values_fall_back(self):
        cfg = VisionConfig(env={
            "VISION_MAX_ELEMENTS": "abc",
            "VISION_OBSERVE_TIMEOUT": "not-a-number",
        })
        self.assertEqual(cfg.max_elements, 80)
        self.assertEqual(cfg.observe_timeout, 120.0)


class TestFrameStore(unittest.TestCase):
    def make_store(self, capacity=DEFAULT_FRAME_CAPACITY, ttl=DEFAULT_FRAME_TTL):
        t = [100.0]
        store = FrameStore(capacity=capacity, ttl=ttl, clock=lambda: t[0])
        return store, t

    def test_put_and_lookup_ok(self):
        store, _ = self.make_store()
        frame = make_frame("frame-a")
        store.put(frame, [make_element("e1")])
        entry, reason = store.lookup("frame-a")
        self.assertEqual(reason, "ok")
        self.assertIs(entry.frame, frame)
        self.assertEqual(entry.elements["e1"].text, "登录")

    def test_capacity_eviction_marks_expired(self):
        store, _ = self.make_store(capacity=2)
        store.put(make_frame("frame-1"), [])
        store.put(make_frame("frame-2"), [])
        store.put(make_frame("frame-3"), [])
        _, r1 = store.lookup("frame-1")
        _, r2 = store.lookup("frame-2")
        _, r3 = store.lookup("frame-3")
        self.assertEqual((r1, r2, r3), ("expired", "ok", "ok"))

    def test_ttl_expiry(self):
        store, t = self.make_store(ttl=600.0)
        store.put(make_frame("frame-ttl"), [make_element("e1")])
        t[0] = 100.0 + 600.0  # 恰好等于 TTL，未过期
        _, reason = store.lookup("frame-ttl")
        self.assertEqual(reason, "ok")
        t[0] = 100.0 + 600.5  # 超过 TTL
        _, reason = store.lookup("frame-ttl")
        self.assertEqual(reason, "expired")
        # 过期后进入墓碑，再次查询仍报 expired 而非 unknown
        _, reason = store.lookup("frame-ttl")
        self.assertEqual(reason, "expired")

    def test_unknown_frame(self):
        store, _ = self.make_store()
        _, reason = store.lookup("frame-never")
        self.assertEqual(reason, "unknown")

    def test_get_element_paths(self):
        store, _ = self.make_store()
        frame = make_frame("frame-e")
        store.put(frame, [make_element("e1")])
        f, el, reason = store.get_element("frame-e", "e1")
        self.assertEqual(reason, "ok")
        self.assertIs(f, frame)
        self.assertEqual(el.element_id, "e1")
        _, _, reason = store.get_element("frame-e", "e404")
        self.assertEqual(reason, "element_missing")
        _, _, reason = store.get_element("frame-404", "e1")
        self.assertEqual(reason, "unknown")

    def test_duplicate_put_overwrites(self):
        store, _ = self.make_store()
        frame = make_frame("frame-d")
        store.put(frame, [make_element("e1")])
        store.put(frame, [make_element("e2")])
        entry, reason = store.lookup("frame-d")
        self.assertEqual(reason, "ok")
        self.assertIn("e2", entry.elements)
        self.assertNotIn("e1", entry.elements)

    def test_concurrent_puts_thread_safe(self):
        store, _ = self.make_store(capacity=10)
        errors = []

        def worker(n):
            try:
                for i in range(20):
                    store.put(make_frame(f"frame-{n}-{i}"), [])
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(errors, [])
        self.assertLessEqual(len(store._entries), 10)

    def test_invalid_params(self):
        with self.assertRaises(ValueError):
            FrameStore(capacity=0)
        with self.assertRaises(ValueError):
            FrameStore(ttl=0)

    def test_clear(self):
        store, _ = self.make_store()
        store.put(make_frame("frame-c"), [])
        store.clear()
        _, reason = store.lookup("frame-c")
        self.assertEqual(reason, "unknown")


if __name__ == "__main__":
    unittest.main()
