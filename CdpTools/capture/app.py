"""
element_capture_qt.py -- Qt 元素捕获器（CDP 原生拾取 + 层级/标签两级勾选 + 匹配计数）

元素记录格式（就是元素库 JSON 里存的结构）：
    node_path          从 html 到目标元素的完整链路（每层记 tag/attributes/index/sibling_count/innerText）
    checked_nodes      勾选"参与定位"的层索引
    node_match_rules   每层的属性匹配规则 {层索引: {属性名: [匹配方式, 值, 是否启用]}}

界面：
    顶部     连接栏（启动 Chrome / 连接 / 页面 / 开始拾取 / 截图拾取）
    左栏     元素库资源管理器 —— 分组像文件夹（可展开/折叠），组下是元素名；
             可新建/删除分组、重命名/删除元素、刷新（都直接写回 json）
    右栏     选中元素的详情 —— 层级勾选情况（✓/✗ + 启用的标签规则）
    编辑窗口 拾取后自动打开（双击左栏元素也可打开）：
             层级勾选 → 标签规则 → 统计匹配数量（同时在网页上标记全部匹配：
             橙色框 + 左上角序号，滚动跟随）→ “标记全部匹配 / 清除标记”
             → 验证操作（点击元素 / 读取文本 / 写入文本）→ 填名选组保存

交互：
    1. 点"打开 ..."选中要维护的 json（或"新建 ..."一个）；下次启动自动恢复该文件。
       "总览 ..."是独立的按分组查看窗口（非模态，自动同步）。
    2. 填端口（默认 9223）→ 连接 → 下拉框选页面
    3. 点"开始拾取"→ 在浏览器里移动鼠标（Chrome 原生高亮+信息浮层）→ 单击目标元素
       （这条依赖真实鼠标输入，要求 Chrome 窗口可见、有焦点）
    4. Chrome 窗口在屏幕外 / 被挡住 / 标签页在后台时，用"截图拾取"：
       截取当前视口显示成图，在图上单击即可捕获（命中走 DOM.getNodeForLocation，
       与页面可见性无关）；目标不在截图里就先"向下滚动"再"刷新截图"
    5. 弹出的编辑窗口里：左栏勾选参与定位的层，右栏勾选/编辑每层的标签规则；
       点"统计匹配数量"看命中几个，网页上会同时标出全部匹配（橙框 + 左上角序号，
       滚动/缩放跟随）；再点"标记全部匹配"可切换清除；
       用"点击元素 / 读取文本 / 写入文本"在页面上实测定位是否命中目标
    6. 填元素名、选好分组 → 保存：追加进当前元素库（同分组同名则更新），
       旧元素不丢；同一文件用多个分组区分不同标签页的元素

依赖：PyQt5、websocket-client
"""

from __future__ import annotations

import os
import sys
import traceback

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from .config import writable_dir
from .ui.main_window import CaptureWindow
from .ui.theme import build_qss


def _install_crash_log() -> None:
    """把未捕获异常的现场落盘。

    PyQt5 对槽内未捕获异常的处理是：先调 sys.excepthook，再 qFatal abort
    （用户看到的就是整个程序闪退）。这里借 excepthook 把 traceback 追加写入
    可写目录，闪退后仍有现场可查；stderr 输出保持默认行为。
    """
    log_path = os.path.join(writable_dir(), "capture_error.log")

    def hook(exc_type, exc, tb):
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write("\n" + "=" * 60 + "\n")
                traceback.print_exception(exc_type, exc, tb, file=fh)
        except Exception:
            pass
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = hook


def _apply_theme(app: QApplication) -> None:
    """Fusion 风格 + 全局 QSS：外观统一由 ui/theme.py 定义（样式单一定义点）。"""
    app.setStyle("Fusion")
    app.setStyleSheet(build_qss())


def main() -> int:
    _install_crash_log()
    # High-DPI：必须在 QApplication 创建之前设置属性；CAPTURE_NO_HIDPI=1 可回退
    # （混合 DPI 多屏偶发缩放异常时使用）
    if os.getenv("CAPTURE_NO_HIDPI", "") != "1":
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    _apply_theme(app)
    win = CaptureWindow()
    win.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())

