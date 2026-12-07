"""CDP 页面截图捕获（P3）：复用 CdpTools Browser 生命周期。

设计：
- 模块内维护单例浏览器会话（按配置端口），首个 URL 触发启动（headless）；
- 同一 URL 重复观察直接重截图，不同 URL 导航当前标签页（MVP 单标签模型），
  保证 frame_id 与页面状态可绑定（P4 点击依赖此会话）；
- 浏览器进程在进程退出时清理（atexit），单次工具超时由慢工具层控制；
- URL 仅允许 http/https/file 协议，其余拒绝（防 file:// 之外的协议注入）。

CdpTools / PyChromeDevTools 延迟导入：未安装或路径缺失时抛 CaptureError。
"""
from __future__ import annotations

import atexit
import base64
import logging
import sys
import threading
import urllib.parse
import urllib.request
from pathlib import Path

from .base import CaptureError, build_frame_from_bytes

logger = logging.getLogger("miniagent")

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CDP_TOOLS_DIR = PROJECT_ROOT / "CdpTools"
_ALLOWED_SCHEMES = ("http", "https")
DEFAULT_VIEWPORT = {"width": 1280, "height": 720}


def validate_page_url(page_url: str, allow_file: bool = False) -> str:
    """URL 白名单：http/https 始终允许；file:// 需显式开启（A1 防本地敏感文件被 OCR）。"""
    url = (page_url or "").strip()
    if not url:
        raise CaptureError("page_url 不能为空")
    scheme = (urllib.parse.urlparse(url).scheme or "").lower()
    if scheme == "file":
        if not allow_file:
            raise CaptureError(
                "file:// 协议默认禁用（防止本地敏感文件被截图识别）；"
                "仅受控测试页可通过 VISION_ALLOW_FILE_URL=1 开启"
            )
        return url
    if scheme not in _ALLOWED_SCHEMES:
        raise CaptureError(f"不支持的页面协议: {scheme or '(空)'}（仅 http/https）")
    return url


def _port_alive(port: int, timeout: float = 1.0) -> bool:
    """探测 CDP 调试端口是否存活（不依赖 CdpTools 导入）。"""
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/json/version", timeout=timeout
        ) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001
        return False


class _CdpSessionManager:
    """单例浏览器会话管理：懒启动、URL 导航、退出清理。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._browser = None
        self._port = None
        self._headless = True
        self._owned_ports: set[int] = set()  # A1：本进程启动过的端口（端口归属记录）

    def _import_browser(self):
        if str(CDP_TOOLS_DIR) not in sys.path:
            sys.path.insert(0, str(CDP_TOOLS_DIR))
        try:
            from cdp_flow import Browser
        except ImportError as exc:
            raise CaptureError(f"CdpTools 不可用（{exc}）") from exc
        return Browser

    def _select_port(self, requested: int) -> int:
        """A1 端口归属：不复用非本模块启动的浏览器；被占用时自动向后找空闲端口。

        已登记 owned 的端口即使存活也允许复用（是本进程之前启动的实例）。
        """
        candidate = int(requested)
        for _ in range(10):
            if candidate in self._owned_ports or not _port_alive(candidate):
                return candidate
            logger.warning("CDP 端口 %s 被非本模块浏览器占用，尝试下一端口", candidate)
            candidate += 1
        raise CaptureError(
            f"CDP 端口段 {requested}~{requested + 9} 均被非本模块浏览器占用，无法安全启动"
        )

    def _ensure_browser(self, port: int, headless: bool):
        Browser = self._import_browser()
        # 只复用本进程已启动且存活的浏览器（绝不接管外部浏览器实例）
        if self._browser is not None and self._browser.is_alive():
            return self._browser
        if self._browser is not None:
            try:
                self._browser.close(kill=True)
            except Exception:  # noqa: BLE001
                pass
        actual_port = self._select_port(port)
        self._browser = Browser.launch(
            port=actual_port, url="about:blank", headless=headless,
            window_size=(DEFAULT_VIEWPORT["width"], DEFAULT_VIEWPORT["height"]),
        )
        self._owned_ports.add(actual_port)
        self._port = actual_port
        self._headless = headless
        logger.info("CDP 浏览器已启动 port=%s headless=%s", actual_port, headless)
        return self._browser

    def get_tab(self, page_url: str, port: int, headless: bool):
        # A2 并发安全：启动/导航全程持锁（RLock，_ensure_browser 内部可重入）
        with self._lock:
            browser = self._ensure_browser(port, headless)
            tab = browser.current
            if tab is None:
                tab = browser.new_tab(page_url)
            elif tab.url != page_url:
                tab.goto(page_url, wait_load=True)
            tab.wait_ready(timeout=15)
            return tab

    def peek_tab(self):
        """只探查当前标签页，不导航、不启动浏览器；供陈旧帧检查使用。"""
        with self._lock:
            if self._browser is not None and self._browser.is_alive():
                return self._browser.current
            return None

    def close(self):
        with self._lock:
            if self._browser is not None:
                try:
                    self._browser.close(kill=True)
                except Exception:  # noqa: BLE001
                    pass
                self._browser = None


_MANAGER = _CdpSessionManager()
atexit.register(_MANAGER.close)


def reset_cdp_session() -> None:
    """测试/重载用：关闭并清空 CDP 浏览器会话。"""
    _MANAGER.close()


def peek_current_tab():
    """探查当前标签页（不导航/不启动浏览器）；无会话或浏览器已退出时返回 None。

    供 vision_click 的陈旧帧检查使用：只有当前标签页仍停留在
    frame.page_url 时才允许点击。
    """
    return _MANAGER.peek_tab()


def capture_cdp_page(
    page_url: str, port: int = 9335, headless: bool = True, allow_file: bool = False
):
    """对 CDP 页面截图并构建 Frame（viewport/DPR/滚动取自页面实测值）。"""
    url = validate_page_url(page_url, allow_file=allow_file)
    try:
        tab = _MANAGER.get_tab(url, port, headless)
        session = tab.session  # property（CdpSession）
        session.call("Page.enable")
        result = session.call(
            "Page.captureScreenshot",
            format="png",
            captureBeyondViewport=False,
            optimizeForSpeed=True,
        )
        data = base64.b64decode(result["data"])
        metrics = session.evaluate(
            "({w: window.innerWidth, h: window.innerHeight,"
            " dpr: window.devicePixelRatio,"
            " sx: window.scrollX, sy: window.scrollY})") or {}
        viewport = {
            "width": int(metrics.get("w") or DEFAULT_VIEWPORT["width"]),
            "height": int(metrics.get("h") or DEFAULT_VIEWPORT["height"]),
        }
        dpr = float(metrics.get("dpr") or 1.0)
        scroll_x = int(metrics.get("sx") or 0)
        scroll_y = int(metrics.get("sy") or 0)
    except CaptureError:
        raise
    except Exception as exc:  # noqa: BLE001  CDP 连接/导航/截图失败统一 capture_failed
        raise CaptureError(f"CDP 页面截图失败: {exc}") from exc

    frame = build_frame_from_bytes(
        data,
        page_url=url,
        dpr=dpr,
        viewport=viewport,
        scroll_x=scroll_x,
        scroll_y=scroll_y,
    )
    logger.info("CDP capture url=%s %dx%d dpr=%s frame=%s",
                url, frame.width, frame.height, dpr, frame.frame_id)
    return frame
