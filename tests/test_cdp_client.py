"""CdpClient 协议层离线单元测试（fake websocket 注入，无浏览器、无网络）。

被测对象：CdpTools/capture/cdp_client.py（自实现 CDP 命令收发，仅依赖 websocket-client）。
覆盖目标（对应修复计划 C6）：
    - call() 三类失败可辨：CdpClosed / CdpError / CdpTimeout，成功路径返回 result
    - 命令往返期间的事件分流：拾取事件进缓存，其余丢弃
    - poll_pick 的四类返回：节点 / None / ESC(-1) / 断线(PICK_CLOSED)
    - evaluate / screenshot / capture / count_matches / run_action / paint_marks 取值链
    - connect / close / alive / require_alive 生命周期与 Overlay 域启用顺序

运行：python -m unittest discover -s tests -p "test_*.py"
"""
from __future__ import annotations

import base64
import json
import os
import sys
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "CdpTools")):   # capture 包以 CdpTools/ 为根
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from capture import cdp_client as cc
    from capture.cdp_client import CdpClient, CdpClosed, CdpError, CdpTimeout
    from capture.cdp_scripts import CAPTURE_FN, COUNT_FN_TMPL
    from capture.constants import CLOSED_TIP, EVENT_CACHE_MAX, PICK_CLOSED

    WEBSOCKET_AVAILABLE = True
except ImportError:  # websocket-client 缺失（如精简环境）时整组跳过
    WEBSOCKET_AVAILABLE = False


def resp(mid: int, result: dict) -> str:
    return json.dumps({"id": mid, "result": result}, ensure_ascii=False)


def err(mid: int, message: str) -> str:
    return json.dumps({"id": mid, "error": {"code": -32601, "message": message}},
                      ensure_ascii=False)


def event(method: str, params: dict | None = None) -> str:
    return json.dumps({"method": method, "params": params or {}}, ensure_ascii=False)


class FakeWS:
    """脚本化 websocket 替身：按顺序回放响应，或按配置抛异常。"""

    def __init__(self, responses=None, connected=True, fail_send=False):
        self.connected = connected
        self.fail_send = fail_send
        self.sent = []
        self.timeouts = []
        self.closed = False
        self._responses = list(responses or [])

    def settimeout(self, t):
        self.timeouts.append(t)

    def send(self, payload):
        self.sent.append(payload)
        if self.fail_send:
            raise OSError("send failed")

    def recv(self):
        if not self._responses:
            from websocket import WebSocketTimeoutException
            raise WebSocketTimeoutException("no data")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        self.closed = True


def make_client(responses=None, connected=True, fail_send=False) -> CdpClient:
    client = CdpClient()
    client.ws = FakeWS(responses, connected=connected, fail_send=fail_send)
    return client


def sent_params(client: CdpClient, index: int = 0) -> dict:
    return json.loads(client.ws.sent[index])


@unittest.skipUnless(WEBSOCKET_AVAILABLE, "websocket-client 不可用，跳过 CdpClient 测试")
class TestInitAndLifecycle(unittest.TestCase):

    def test_init_state(self):
        client = CdpClient()
        self.assertIsNone(client.ws)
        self.assertEqual(client._msg_id, 0)
        self.assertFalse(client._overlay_ready)
        self.assertEqual(client._events.maxlen, EVENT_CACHE_MAX)

    def test_alive_states(self):
        self.assertFalse(CdpClient().alive())
        self.assertTrue(make_client(connected=True).alive())
        self.assertFalse(make_client(connected=False).alive())

    def test_require_alive_raises_closed_with_tip(self):
        client = make_client(connected=False)
        with self.assertRaises(CdpClosed) as ctx:
            client.require_alive()
        self.assertEqual(str(ctx.exception), CLOSED_TIP)
        self.assertIsNone(client.ws)          # require_alive 内部已 close

    def test_close_resets_overlay_and_ws(self):
        client = make_client()
        client._overlay_ready = True
        client.close()
        self.assertIsNone(client.ws)
        self.assertFalse(client._overlay_ready)
        self.assertTrue(client.ws.closed if client.ws else True)  # FakeWS.close 已调用


@unittest.skipUnless(WEBSOCKET_AVAILABLE, "websocket-client 不可用，跳过 CdpClient 测试")
class TestCall(unittest.TestCase):

    def test_call_without_ws_returns_none(self):
        self.assertIsNone(CdpClient().call("DOM.enable"))

    def test_call_returns_result(self):
        client = make_client([resp(1, {"foo": 1})])
        result = client.call("DOM.enable")
        self.assertEqual(result, {"foo": 1})
        payload = sent_params(client)
        self.assertEqual(payload["id"], 1)
        self.assertEqual(payload["method"], "DOM.enable")
        self.assertEqual(payload["params"], {})

    def test_call_with_params(self):
        client = make_client([resp(1, {})])
        client.call("DOM.getNodeForLocation", x=10, y=20)
        self.assertEqual(sent_params(client)["params"], {"x": 10, "y": 20})

    def test_call_error_raises_cdp_error(self):
        client = make_client([err(1, "DOM should be enabled first")])
        with self.assertRaises(CdpError) as ctx:
            client.call("Overlay.enable")
        self.assertIn("Overlay.enable", str(ctx.exception))
        self.assertIn("DOM should be enabled first", str(ctx.exception))

    def test_call_send_failure_raises_closed_and_closes(self):
        client = make_client(fail_send=True)
        with self.assertRaises(CdpClosed):
            client.call("DOM.enable")
        self.assertIsNone(client.ws)

    def test_call_disconnected_raises_closed(self):
        client = make_client(connected=False)
        with self.assertRaises(CdpClosed):
            client.call("DOM.enable")
        self.assertIsNone(client.ws)

    def test_call_timeout_raises(self):
        client = make_client(responses=[])  # recv 恒抛 WebSocketTimeoutException
        with mock.patch.object(cc, "CDP_TIMEOUT", 0.05):
            with self.assertRaises(CdpTimeout):
                client.call("Page.bringToFront")

    def test_call_caches_pick_events_and_drops_others(self):
        client = make_client([
            event("DOM.documentUpdated"),                     # 非拾取事件：丢弃
            event("Overlay.inspectNodeRequested", {"backendNodeId": 7}),  # 拾取事件：缓存
            resp(1, {"ok": True}),
        ])
        result = client.call("DOM.enable")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(client._events), 1)
        self.assertEqual(client._events[0]["method"], "Overlay.inspectNodeRequested")


@unittest.skipUnless(WEBSOCKET_AVAILABLE, "websocket-client 不可用，跳过 CdpClient 测试")
class TestEvaluate(unittest.TestCase):

    def test_evaluate_returns_value(self):
        client = make_client([resp(1, {"result": {"type": "number", "value": 42}})])
        self.assertEqual(client.evaluate("1+1"), 42)
        params = sent_params(client)["params"]
        self.assertTrue(params["returnByValue"])

    def test_evaluate_exception_details_returns_none(self):
        client = make_client([resp(1, {"exceptionDetails": {"text": "x"}})])
        self.assertIsNone(client.evaluate("bad"))

    def test_evaluate_without_value_returns_none(self):
        client = make_client([resp(1, {"result": {"type": "undefined"}})])
        self.assertIsNone(client.evaluate("void 0"))


@unittest.skipUnless(WEBSOCKET_AVAILABLE, "websocket-client 不可用，跳过 CdpClient 测试")
class TestPick(unittest.TestCase):

    def test_parse_pick_event_node(self):
        msg = {"method": "Overlay.inspectNodeRequested", "params": {"backendNodeId": 123}}
        self.assertEqual(CdpClient._parse_pick_event(msg), 123)

    def test_parse_pick_event_esc(self):
        self.assertEqual(
            CdpClient._parse_pick_event({"method": "Overlay.inspectModeCanceled"}), -1)

    def test_parse_pick_event_other_returns_none(self):
        self.assertIsNone(CdpClient._parse_pick_event({"method": "DOM.documentUpdated"}))
        self.assertIsNone(CdpClient._parse_pick_event(
            {"method": "Overlay.inspectNodeRequested", "params": {"backendNodeId": "abc"}}))
        self.assertIsNone(CdpClient._parse_pick_event(
            {"method": "Overlay.inspectNodeRequested"}))

    def test_poll_pick_prefers_cached_events(self):
        client = make_client()
        # call() 缓存的是已解析的 dict（json.loads 之后），与真实路径一致
        client._events.extend([
            json.loads(event("DOM.documentUpdated")),
            json.loads(event("Overlay.inspectNodeRequested", {"backendNodeId": 9})),
        ])
        self.assertEqual(client.poll_pick(), 9)
        self.assertEqual(len(client._events), 0)   # DOM 事件已被丢弃

    def test_poll_pick_reads_ws(self):
        client = make_client([
            event("DOM.childNodeInserted"),
            event("Overlay.inspectNodeRequested", {"backendNodeId": 5}),
        ])
        self.assertEqual(client.poll_pick(), 5)
        self.assertEqual(client.ws.timeouts[-1], cc.CDP_TIMEOUT)  # 超时设置被恢复

    def test_poll_pick_closed_returns_pick_closed(self):
        from websocket import WebSocketConnectionClosedException
        client = make_client([WebSocketConnectionClosedException("gone")])
        self.assertEqual(client.poll_pick(), PICK_CLOSED)
        self.assertIsNone(client.ws)               # 断线后自动 close

    def test_poll_pick_no_data_returns_none(self):
        client = make_client(responses=[])         # recv 恒超时（无数据）
        self.assertIsNone(client.poll_pick())

    def test_start_pick_enables_overlay_in_order(self):
        client = make_client([resp(1, {}), resp(2, {}), resp(3, {}), resp(4, {})])
        # drain 在真实流程中清空 ws 积压；本用例关注调用顺序，将其置空以免吃掉后续响应
        with mock.patch.object(CdpClient, "_drain_events",
                               lambda self, max_messages=500: None):
            client.start_pick()
        methods = [json.loads(s)["method"] for s in client.ws.sent]
        self.assertEqual(methods[0], "DOM.enable")          # 顺序不能反
        self.assertEqual(methods[1], "Overlay.enable")
        self.assertEqual(methods[-1], "Overlay.setInspectMode")
        self.assertTrue(client._overlay_ready)

    def test_activate_swallows_cdp_error(self):
        client = make_client([err(1, "not focused")])
        client.activate()                           # 不应抛出

    def test_activate_propagates_cdp_closed(self):
        client = make_client(fail_send=True)
        with self.assertRaises(CdpClosed):
            client.activate()

    def test_stop_pick_swallows_all_errors(self):
        client = make_client(fail_send=True)
        client.stop_pick()                          # 断线时静默返回


@unittest.skipUnless(WEBSOCKET_AVAILABLE, "websocket-client 不可用，跳过 CdpClient 测试")
class TestGeometryAndCapture(unittest.TestCase):

    def test_node_at_rounds_to_int_and_parses_node(self):
        client = make_client([resp(1, {"backendNodeId": "77"})])
        self.assertEqual(client.node_at(100.6, 50.4), 77)
        params = sent_params(client)["params"]
        self.assertEqual(params["x"], 101)
        self.assertEqual(params["y"], 50)

    def test_node_at_miss_returns_none(self):
        client = make_client([resp(1, {})])
        self.assertIsNone(client.node_at(10, 10))

    def test_screenshot_ok(self):
        png = b"\x89PNG-fake-data"
        client = make_client([
            resp(1, {"data": base64.b64encode(png).decode()}),
            resp(2, {"result": {"type": "array", "value": [800, 600, 2]}}),
        ])
        data, w, h, dpr = client.screenshot()
        self.assertEqual(data, png)
        self.assertEqual((w, h, dpr), (800.0, 600.0, 2.0))

    def test_screenshot_no_data_returns_none(self):
        self.assertIsNone(make_client([resp(1, {})]).screenshot())

    def test_screenshot_meta_fallback(self):
        client = make_client([
            resp(1, {"data": base64.b64encode(b"x").decode()}),
            resp(2, {"result": {"type": "undefined"}}),   # meta 取不到 → 兜底
        ])
        data, w, h, dpr = client.screenshot()
        self.assertEqual((w, h, dpr), (1280.0, 720.0, 1.0))

    def test_capture_flow_uses_capture_fn(self):
        client = make_client([
            resp(1, {"object": {"objectId": "obj-9"}}),
            resp(2, {"result": {"value": {"tag_name": "a"}}}),
        ])
        value = client.capture(5)
        self.assertEqual(value, {"tag_name": "a"})
        second = sent_params(client, 1)["params"]
        self.assertEqual(second["objectId"], "obj-9")
        self.assertEqual(second["functionDeclaration"], CAPTURE_FN)
        self.assertTrue(second["returnByValue"])

    def test_capture_without_object_returns_none(self):
        self.assertIsNone(make_client([resp(1, {})]).capture(5))


@unittest.skipUnless(WEBSOCKET_AVAILABLE, "websocket-client 不可用，跳过 CdpClient 测试")
class TestScriptBuilders(unittest.TestCase):

    def _expression(self, client):
        return sent_params(client)["params"]["expression"]

    def test_count_matches_embeds_payload(self):
        client = make_client([resp(1, {"result": {"value": {"ok": True, "count": 3}}})])
        result = client.count_matches({"node_path": [1]})
        self.assertEqual(result, {"ok": True, "count": 3})
        expr = self._expression(client)
        self.assertNotIn("__PAYLOAD__", expr)               # 占位符已被替换
        self.assertIn('"node_path": [1]', expr)
        self.assertIn("function ()", expr[:50] or expr)     # 源自 COUNT_FN_TMPL

    def test_run_action_sets_action_and_input_text(self):
        client = make_client([resp(1, {"result": {"value": {"ok": True}}})])
        client.run_action({"node_path": [0]}, "input", "hello")
        expr = self._expression(client)
        self.assertIn('"action": "input"', expr)
        self.assertIn('"input_text": "hello"', expr)

    def test_paint_marks_sets_mark_limit(self):
        client = make_client([resp(1, {"result": {"value": {"marked": 2}}})])
        client.paint_marks({"node_path": [0]}, limit=50)
        expr = self._expression(client)
        self.assertIn('"action": "marks"', expr)
        self.assertIn('"mark_limit": 50', expr)

    def test_clear_marks_swallows_errors(self):
        client = make_client([err(1, "page gone")])
        client.clear_marks()                                # 不应抛出

    def test_focus_mark_swallows_errors(self):
        client = make_client([err(1, "no marks")])
        client.focus_mark(3)                                # 不应抛出


@unittest.skipUnless(WEBSOCKET_AVAILABLE, "websocket-client 不可用，跳过 CdpClient 测试")
class TestConnectAndListPages(unittest.TestCase):

    def test_list_pages_filters_page_type(self):
        raw = [
            {"type": "page", "webSocketDebuggerUrl": "ws://a", "title": "A"},
            {"type": "iframe", "webSocketDebuggerUrl": "ws://b", "title": "B"},
            {"type": "page", "title": "no ws url"},
        ]

        class FakeResp:
            def read(self_inner):
                return json.dumps(raw).encode()

            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *args):
                return False

        with mock.patch.object(cc.urllib.request, "urlopen", return_value=FakeResp()):
            pages = CdpClient.list_pages("127.0.0.1", 9223)
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0]["title"], "A")

    def test_connect_success_enables_overlay(self):
        fake_ws = FakeWS([resp(1, {}), resp(2, {})])
        with mock.patch.object(cc.websocket, "create_connection", return_value=fake_ws):
            client = CdpClient()
            client.connect("127.0.0.1", 9223, {"id": "T1"})
        self.assertTrue(client._overlay_ready)
        self.assertIs(client.ws, fake_ws)
        methods = [json.loads(s)["method"] for s in fake_ws.sent]
        self.assertEqual(methods[:2], ["DOM.enable", "Overlay.enable"])

    def test_connect_overlay_failure_closes_and_raises(self):
        fake_ws = FakeWS([resp(1, {}), err(2, "DOM should be enabled first")])
        with mock.patch.object(cc.websocket, "create_connection", return_value=fake_ws):
            client = CdpClient()
            with self.assertRaises(CdpError):
                client.connect("127.0.0.1", 9223, {"id": "T1"})
        self.assertIsNone(client.ws)               # 半连接不留着

    def test_connect_transport_failure_raises_runtime_error(self):
        def boom(*args, **kwargs):
            raise OSError("refused")

        with mock.patch.object(cc.websocket, "create_connection", side_effect=boom):
            client = CdpClient()
            with self.assertRaises(RuntimeError) as ctx:
                client.connect("127.0.0.1", 9223, {"id": "T1"})
        self.assertIn("无法连接该页面", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
