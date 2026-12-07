"""CDP 客户端（自实现命令收发，只依赖 websocket-client）。"""
from __future__ import annotations

import base64
import collections
import json
import time
import urllib.request

import websocket
from websocket import (
    WebSocketConnectionClosedException,
    WebSocketException,
    WebSocketTimeoutException,
)

from .cdp_scripts import CAPTURE_FN, COUNT_FN_TMPL
from .constants import (
    CDP_TIMEOUT,
    CLOSED_TIP,
    EVENT_CACHE_MAX,
    HIGHLIGHT_CONFIG,
    LIST_TIMEOUT,
    PICK_CLOSED,
    PICK_EVENTS,
    POLL_MAX_MESSAGES,
)


# --------------------------------------------------------------------------- #
# CDP 客户端（自实现命令收发，只依赖 websocket-client）
# --------------------------------------------------------------------------- #
class CdpClosed(RuntimeError):
    """CDP 会话已断开：页面被关、浏览器退出、target 被替换。

    拿它当"错误提示"用：UI 捕获后复位拾取状态并提示重连，不再往下抛。
    """


class CdpError(RuntimeError):
    """CDP 命令被协议层拒绝（响应里带 error）。

    典型例子：Overlay.enable 在 DOM.enable 之前调用，返回
    "DOM should be enabled first"。这类错误必须让用户看见，不能当成功。
    """


class CdpTimeout(RuntimeError):
    """命令在 CDP_TIMEOUT 内没等到响应（页面无响应 / 主线程被长任务占住）。"""


class CdpClient:
    """薄封装：连接目标页、发命令、拾取与采集。

    为什么不用 PyChromeDevTools 的命令收发（1.0.4）：
      1. 每条命令前先 pop_messages()，把已到达的事件（含 Overlay 的点击事件）直接丢掉；
      2. wait_result() 只认 result 不认 error，命令失败时匹配不到响应，会对着
         ws.recv() 死等到超时——每失败一次界面就冻结 CDP_TIMEOUT 秒；
      3. connect_targetID() 的异常回退引用了从没初始化过的 self.tabs。
    这里自己收发：id 匹配就返回，error 立刻抛出，其余事件收进 _events 交给 poll_pick。
    只在 Qt 主线程调用，不需要加锁。
    """

    def __init__(self) -> None:
        self.ws = None
        self.host = "127.0.0.1"
        self.port = 9223
        self.current: dict | None = None
        self._msg_id = 0
        self._events: collections.deque = collections.deque(maxlen=EVENT_CACHE_MAX)
        self._overlay_ready = False

    # ---------------- 连接 ----------------
    @staticmethod
    def list_pages(host: str, port: int) -> list:
        with urllib.request.urlopen(f"http://{host}:{port}/json",
                                    timeout=LIST_TIMEOUT) as resp:
            raw = json.loads(resp.read().decode("utf-8", errors="replace"))
        return [t for t in raw if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]

    def connect(self, host: str, port: int, tab: dict) -> None:
        self.close()
        self.host, self.port, self.current = host, port, tab
        self._msg_id = 0
        self._events.clear()
        url = f"ws://{host}:{port}/devtools/page/{tab['id']}"
        try:
            ws = websocket.create_connection(url, timeout=CDP_TIMEOUT,
                                             suppress_origin=True)
        except Exception as exc:
            raise RuntimeError(f"无法连接该页面：{exc}") from exc
        ws.settimeout(CDP_TIMEOUT)
        self.ws = ws
        try:
            self._enable_overlay()
        except Exception:
            self.close()                    # 只连上一半的会话不要留着
            raise

    def close(self) -> None:
        ws, self.ws = self.ws, None
        self._overlay_ready = False
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def _enable_overlay(self) -> None:
        """启用拾取所需的域——顺序不能反。

        Chrome 的 Overlay 域依赖 DOM agent：不先 DOM.enable，Overlay.enable 会直接
        返回 error "DOM should be enabled first"；Overlay 没真正启用时，
        setInspectMode 就算回 OK 也不会推送 inspectNodeRequested，表现就是
        "点了开始拾取没反应、鼠标还是普通光标"。
        DOM.enable 之后页面 DOM 变更会推事件，call / poll_pick 一律丢弃，不占内存。
        """
        self.call("DOM.enable")
        self.call("Overlay.enable")
        self._overlay_ready = True
        self._drain_events()                # DOM.enable 会先灌一批初始节点事件

    # ---------------- 连接状态 ----------------
    def alive(self) -> bool:
        """连接是否还活着。

        页面关掉 / 浏览器退出后 ws 对象还在，只是已经断开；不能只看"有没有对象"。
        """
        ws = self.ws
        if ws is None:
            return False
        # 老版本 websocket-client 没有 connected 属性，缺省按"还活着"处理
        return bool(getattr(ws, "connected", True))

    def require_alive(self) -> None:
        """死了就抛 CdpClosed，把"连接已断开"变成一句能展示给人看的话。"""
        if not self.alive():
            self.close()
            raise CdpClosed(CLOSED_TIP)

    # ---------------- 命令 ----------------
    def call(self, cmd: str, **kwargs):
        """发一条 CDP 命令，返回响应里的 result。

        三种失败各自可辨：CdpClosed（连接断了）、CdpError（命令被拒）、
        CdpTimeout（超时）。错误必须抛出去——上一版把 error 响应当成功，
        结果 Overlay 根本没启用，界面却显示"请在浏览器中点击"。
        """
        ws = self.ws
        if ws is None:
            return None
        if not getattr(ws, "connected", True):
            self.close()
            raise CdpClosed(CLOSED_TIP)

        self._msg_id += 1
        mid = self._msg_id
        payload = json.dumps({"id": mid, "method": cmd, "params": kwargs},
                             ensure_ascii=False)
        try:
            ws.settimeout(CDP_TIMEOUT)      # poll_pick 会临时改成 0，这里恢复
            ws.send(payload)
        except (WebSocketException, OSError) as exc:
            self.close()
            raise CdpClosed(CLOSED_TIP) from exc

        deadline = time.time() + CDP_TIMEOUT
        while True:
            if time.time() >= deadline:
                raise CdpTimeout(
                    f"{cmd} 超时（{CDP_TIMEOUT}s）：页面可能正忙，稍后重试")
            try:
                raw = ws.recv()
            except WebSocketTimeoutException:
                continue                    # 循环开头判总超时，这里不再等
            except (WebSocketException, OSError) as exc:
                self.close()
                raise CdpClosed(CLOSED_TIP) from exc
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("id") == mid:
                error = msg.get("error")
                if error:
                    text = error.get("message") if isinstance(error, dict) else str(error)
                    raise CdpError(f"{cmd} 失败：{text}")
                return msg.get("result", {})
            # 别的消息只是事件：拾取事件留着（用户可能在这期间点了页面），
            # 其余（DOM 变更、控制台等）一律丢，攒着只会吃内存
            if msg.get("method") in PICK_EVENTS:
                self._events.append(msg)

    def evaluate(self, expression: str, await_promise: bool = False):
        """执行 JS 并按值取回结果。"""
        res = self.call("Runtime.evaluate", expression=expression,
                        returnByValue=True, awaitPromise=await_promise)
        if not res or "exceptionDetails" in res:
            return None
        inner = res.get("result", {})
        if isinstance(inner, dict) and "value" in inner:
            return inner.get("value")
        return None

    def _drain_events(self, max_messages: int = 500) -> None:
        """丢掉积压在 ws 里的事件。

        DOM 域启用后，页面每次节点变更都会推事件；不拾取的时候没人读，
        攒多了会让下一条命令的等待被拖慢。只在进出拾取时按条数清一次，
        不写成 while True——页面 DOM 抖动时那会变成新的卡死点。
        """
        ws = self.ws
        if ws is None:
            return
        try:
            ws.settimeout(0)
            for _ in range(max_messages):
                try:
                    ws.recv()
                except Exception:
                    break
        finally:
            try:
                ws.settimeout(CDP_TIMEOUT)
            except Exception:
                pass

    # ---------------- 拾取 ----------------
    def activate(self) -> None:
        """把标签页提到前台。

        不做这一步的话：你刚点完 Qt 上的"开始拾取"，系统焦点还在 Qt 窗口上，
        Chrome 要等你在页面上再点一次，inspect 的鼠标追踪才真正生效。
        只 bringToFront，不再改窗口状态：把最大化的窗口还原会闪屏、触发整页重排，
        副作用比省下的那一次点击更大。
        """
        try:
            self.call("Page.bringToFront")
        except CdpClosed:
            raise
        except (CdpError, CdpTimeout):
            pass

    def start_pick(self) -> None:
        """进入拾取模式。失败抛 CdpClosed / CdpError / CdpTimeout，由 UI 显示原因。"""
        self.require_alive()
        if not self._overlay_ready:
            self._enable_overlay()          # 域没开时点了页面也不会有事件
        self.activate()                     # 先抢焦点再进拾取，省掉"额外点一次"
        self.call("Overlay.setInspectMode", mode="searchForNode",
                  highlightConfig=HIGHLIGHT_CONFIG)

    def stop_pick(self) -> None:
        """退出检查模式。连接已断时静默返回：没有会话可退，UI 那边会复位状态。"""
        try:
            self.call("Overlay.setInspectMode", mode="none",
                      highlightConfig=HIGHLIGHT_CONFIG)
        except (CdpClosed, CdpError, CdpTimeout):
            pass
        self._drain_events()                # 拾取期间的杂事件顺手清掉

    @staticmethod
    def _parse_pick_event(msg: dict):
        """把一条 CDP 事件翻译成拾取结果：backendNodeId / -1（ESC）/ None（无关事件）。"""
        method = msg.get("method")
        if method == "Overlay.inspectNodeRequested":
            node = (msg.get("params") or {}).get("backendNodeId")
            try:
                return int(node) if node else None
            except (TypeError, ValueError):
                return None
        if method == "Overlay.inspectModeCanceled":
            return -1
        return None

    def poll_pick(self, max_messages: int = POLL_MAX_MESSAGES):
        """非阻塞读一次拾取事件。

        返回 backendNodeId；无事件返回 None；ESC 返回 -1；连接断了返回 PICK_CLOSED。
        断线单独给个返回值，UI 才能立刻退出"拾取中"，而不是开着定时器空转。

        先消化 call() 期间攒下的事件：用户点得快时，点击事件是在某条命令往返
        途中到达的，那时它进的是 _events，不在 ws 缓冲里。
        """
        budget = max_messages
        while self._events and budget > 0:
            budget -= 1
            hit = self._parse_pick_event(self._events.popleft())
            if hit is not None:
                return hit

        ws = self.ws
        if ws is None or budget <= 0:
            return None
        found = None
        closed = False
        try:
            ws.settimeout(0)                    # 非阻塞：没数据时 recv 立刻抛超时
            for _ in range(budget):
                try:
                    raw = ws.recv()
                except WebSocketConnectionClosedException:
                    closed = True               # 页面/浏览器在这期间没了
                    break
                except WebSocketException:
                    break                       # 含 recv 超时（说明没数据）
                except Exception:
                    break
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                hit = self._parse_pick_event(msg)
                if hit is not None:
                    found = hit
                    break
                # 其余事件（DOM 变更等）直接丢弃，不攒
        except Exception:
            found = None
        finally:
            try:
                ws.settimeout(CDP_TIMEOUT)      # 不恢复的话后续命令会立刻超时
            except Exception:
                pass                            # 死 socket 上 settimeout 会抛，忽略
        if closed:
            self.close()
            return PICK_CLOSED
        return found

    # ---------------- 屏幕外/隐藏窗口拾取 ----------------
    # Overlay.setInspectMode 的命中只认真实鼠标输入（CDP 合成的鼠标事件会被忽略），
    # 页面 hidden（窗口在屏幕外、被挡住、标签页在后台）时更是什么都收不到。
    # 下面两个接口是纯几何/合成路径，不要求窗口可见，也不要求页面拿到焦点。
    def node_at(self, x: float, y: float):
        """按视口 CSS 坐标做命中测试，返回 backendNodeId（没命中返回 None）。

        注意 x/y 必须是整数：协议里 getNodeForLocation 的参数就是 integer，
        传小数会被直接拒掉（返回 error），表现成"点了却没反应"。
        """
        res = self.call("DOM.getNodeForLocation",
                        x=int(round(float(x))), y=int(round(float(y))))
        node = res.get("backendNodeId") if isinstance(res, dict) else None
        try:
            node = int(node)
        except (TypeError, ValueError):
            return None
        return node or None

    def screenshot(self):
        """截取当前视口，返回 (png字节, 视口CSS宽, 视口CSS高, 设备像素比)；失败返回 None。"""
        res = self.call("Page.captureScreenshot", format="png")
        data = res.get("data") if isinstance(res, dict) else None
        if not data:
            return None
        meta = self.evaluate(
            "[window.innerWidth, window.innerHeight, window.devicePixelRatio || 1]")
        if not isinstance(meta, list) or len(meta) < 3:
            meta = [1280, 720, 1]
        return base64.b64decode(data), float(meta[0]), float(meta[1]), float(meta[2]) or 1.0

    # ---------------- 采集 ----------------
    def capture(self, backend_node_id: int):
        resolved = self.call("DOM.resolveNode", backendNodeId=int(backend_node_id))
        object_id = ((resolved or {}).get("object") or {}).get("objectId")
        if not object_id:
            return None
        result = self.call("Runtime.callFunctionOn", objectId=object_id,
                           functionDeclaration=CAPTURE_FN, returnByValue=True,
                           awaitPromise=False)
        value = ((result or {}).get("result") or {}).get("value")
        return value if isinstance(value, dict) else None

    def count_matches(self, payload: dict):
        # str.replace 是纯字面替换、不做正则解析，所以 JSON 里的 $ \ 等字符都是安全的
        script = COUNT_FN_TMPL.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))
        return self.evaluate(script)

    def run_action(self, payload: dict, action: str, text: str = ""):
        """对首个匹配元素执行动作：click / text / input / rects。

        定位算法与 count_matches 同源（同一个脚本里的 action 分支），
        所以验证操作作用的就是界面上统计出来的那个元素。
        """
        data = dict(payload)
        data["action"] = action
        if action == "input":
            data["input_text"] = text
        script = COUNT_FN_TMPL.replace("__PAYLOAD__", json.dumps(data, ensure_ascii=False))
        return self.evaluate(script)

    def paint_marks(self, payload: dict, limit: int = 100):
        """在页面里给全部匹配元素同时画标记框（左上角带序号），滚动/缩放时跟随。

        实现为页面内自绘覆盖层，不依赖 Overlay.highlightRect
        （那个一次只能画一个矩形，且新版 Chrome 改了参数形态，失败还是静默的）。
        """
        data = dict(payload)
        data["action"] = "marks"
        data["mark_limit"] = int(limit)
        script = COUNT_FN_TMPL.replace("__PAYLOAD__", json.dumps(data, ensure_ascii=False))
        return self.evaluate(script)

    def clear_marks(self) -> None:
        """移除页面上的标记框（无论当前规则是否还能定位到元素）。"""
        script = COUNT_FN_TMPL.replace(
            "__PAYLOAD__", json.dumps({"action": "clear_marks"}, ensure_ascii=False))
        try:
            self.evaluate(script)
        except Exception:
            pass

    def focus_mark(self, index: int) -> None:
        """把第 index 个标记滚动到视口中间并短暂强调（1 基序号 - 1 = index）。"""
        try:
            self.evaluate(
                "(window.__elecap_marks__ && window.__elecap_marks__.focus)"
                f" ? window.__elecap_marks__.focus({int(index)}) : false")
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# 启动浏览器的参数对话框
# --------------------------------------------------------------------------- #

