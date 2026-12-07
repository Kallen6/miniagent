"""捕获器主窗：连接栏 + 元素库资源管理器 + 详情面板。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time

from PyQt5.QtCore import QEventLoop, Qt, QTimer
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog,
    QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QSplitter, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ..cdp_client import CdpClient, CdpClosed, CdpError, CdpTimeout
from ..config import HERE, load_launch_config, save_launch_config
from ..constants import PICK_CLOSED, POLL_INTERVAL_MS
from .element_editor import ElementEditorDialog
from .launch_dialog import ChromeLaunchDialog
from .library_viewer import LibraryViewerDialog
from .shot_pick import ShotPickDialog
from .theme import repolish


class CaptureWindow(QMainWindow):

    def __init__(self) -> None:
        super().__init__()
        self.cdp = CdpClient()
        self._lib_path: str = ""                      # 当前维护的元素库文件，保存直接写回它
        self._lib_items: list = []                    # 最近一次读入的库元素（资源管理器数据源）
        self._extra_groups: set = set()               # 会话内新建、文件里还没有元素的分组
        self._current_item: dict | None = None        # 详情面板当前展示的元素
        self._loading_explorer = False                # 重建资源管理器树时屏蔽选中事件
        self._viewer: "LibraryViewerDialog | None" = None   # 元素库总览窗口（复用一个）
        self._editor: "ElementEditorDialog | None" = None   # 元素编辑窗口（复用一个）
        self._shot: "ShotPickDialog | None" = None    # 截图拾取窗口（复用一个）
        self._busy_flag = False                       # 忙碌中，挡住重入操作

        self.timer = QTimer(self)
        self.timer.setInterval(POLL_INTERVAL_MS)
        self.timer.timeout.connect(self.on_poll)

        # 启动浏览器后异步等端口就绪（同步等会把界面冻住十几秒）
        self._port_wait: dict | None = None
        self._port_timer = QTimer(self)
        self._port_timer.setInterval(500)
        self._port_timer.timeout.connect(self._check_port_ready)

        self.setWindowTitle("元素捕获器 — CDP 拾取")
        self.resize(1240, 780)
        self._build_ui()

    # ---------------- 界面 ----------------
    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)

        # 顶部：连接栏
        top = QHBoxLayout()
        top.addWidget(QLabel("地址"))
        self.ed_host = QLineEdit("127.0.0.1")
        self.ed_host.setFixedWidth(110)
        top.addWidget(self.ed_host)
        top.addWidget(QLabel("端口"))
        self.ed_port = QLineEdit("9223")
        self.ed_port.setFixedWidth(70)
        top.addWidget(self.ed_port)
        self.btn_launch = QPushButton("启动 Chrome")
        self.btn_launch.setToolTip("以远程调试模式启动浏览器（自动带上 --remote-allow-origins=*）")
        self.btn_launch.clicked.connect(self.on_launch_chrome)
        top.addWidget(self.btn_launch)
        self.btn_connect = QPushButton("连接")
        self.btn_connect.clicked.connect(self.on_connect)
        top.addWidget(self.btn_connect)
        self.btn_refresh = QPushButton("刷新列表")
        self.btn_refresh.setToolTip("重新枚举标签页（新开了标签页用它）；当前页面还在就不重连")
        self.btn_refresh.clicked.connect(self.on_refresh_pages)
        top.addWidget(self.btn_refresh)
        top.addWidget(QLabel("页面"))
        self.cb_pages = QComboBox()
        self.cb_pages.setMinimumWidth(300)
        self.cb_pages.currentIndexChanged.connect(self.on_page_changed)
        top.addWidget(self.cb_pages, 1)
        self.btn_pick = QPushButton("开始拾取")
        self.btn_pick.setEnabled(False)
        self.btn_pick.clicked.connect(self.on_pick)
        top.addWidget(self.btn_pick)
        self.btn_shot = QPushButton("截图拾取")
        self.btn_shot.setEnabled(False)
        self.btn_shot.setToolTip(
            "Chrome 窗口在屏幕外、被挡住或标签页在后台时用它：\n"
            "把当前视口截图显示出来，在图上点选即可捕获元素\n"
            "（原生拾取在这种状态下收不到鼠标输入）")
        self.btn_shot.clicked.connect(self.on_shot_pick)
        top.addWidget(self.btn_shot)
        outer.addLayout(top)

        # 中部：左 = 元素库资源管理器（分组/元素）；右 = 选中元素的勾选情况
        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self._build_library_panel())
        splitter.addWidget(self._build_detail_panel())
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        outer.addWidget(splitter, 1)

        self.statusBar().showMessage("填端口 → 连接 → 选择页面 → 开始拾取")
        self._restore_library()

    def _build_library_panel(self) -> QWidget:
        """左栏：像 IDE 的资源管理器 —— 分组是文件夹（可展开/折叠），组下是元素。"""
        panel = QGroupBox("元素库")
        v = QVBoxLayout(panel)

        frow = QHBoxLayout()
        self.ed_lib = QLineEdit()
        self.ed_lib.setReadOnly(True)
        self.ed_lib.setPlaceholderText("尚未打开 —— 点“打开”，之后保存都写回该文件")
        frow.addWidget(self.ed_lib, 1)
        self.btn_open_lib = QPushButton("打开 ...")
        self.btn_open_lib.setToolTip("选择已有 json 元素库；新元素追加进去，旧元素原样保留")
        self.btn_open_lib.clicked.connect(self.on_open_library)
        frow.addWidget(self.btn_open_lib)
        self.btn_new_lib = QPushButton("新建 ...")
        self.btn_new_lib.setToolTip("新建一个空元素库文件并设为当前维护目标")
        self.btn_new_lib.clicked.connect(self.on_new_library)
        frow.addWidget(self.btn_new_lib)
        self.btn_view_lib = QPushButton("总览 ...")
        self.btn_view_lib.setToolTip("独立的查看窗口：按分组总览库里全部元素")
        self.btn_view_lib.clicked.connect(self.on_view_library)
        frow.addWidget(self.btn_view_lib)
        v.addLayout(frow)

        trow = QHBoxLayout()
        self.btn_new_group = QPushButton("新建分组")
        self.btn_new_group.clicked.connect(self.on_new_group)
        trow.addWidget(self.btn_new_group)
        self.btn_del_group = QPushButton("删除分组")
        self.btn_del_group.setObjectName("btn_danger")
        self.btn_del_group.setToolTip("把选中分组连同组内元素一起从文件删除（会确认）")
        self.btn_del_group.clicked.connect(self.on_delete_group)
        trow.addWidget(self.btn_del_group)
        self.btn_rename_ele = QPushButton("重命名")
        self.btn_rename_ele.setToolTip("重命名选中的元素")
        self.btn_rename_ele.clicked.connect(self.on_rename_element)
        trow.addWidget(self.btn_rename_ele)
        self.btn_del_ele = QPushButton("删除元素")
        self.btn_del_ele.setObjectName("btn_danger")
        self.btn_del_ele.setToolTip("删除选中的元素（会确认，直接写回文件）")
        self.btn_del_ele.clicked.connect(self.on_delete_element)
        trow.addWidget(self.btn_del_ele)
        self.btn_refresh_lib = QPushButton("刷新")
        self.btn_refresh_lib.setToolTip("重新从磁盘读取（文件可能被本工具之外的操作改过）")
        self.btn_refresh_lib.clicked.connect(self.on_refresh_library)
        trow.addWidget(self.btn_refresh_lib)
        v.addLayout(trow)

        self.tree_lib = QTreeWidget()
        self.tree_lib.setAlternatingRowColors(True)
        self.tree_lib.setHeaderLabels(["分组 / 元素", "标签", "页面"])
        self.tree_lib.setColumnWidth(0, 200)
        self.tree_lib.setColumnWidth(1, 54)
        self.tree_lib.currentItemChanged.connect(self.on_explorer_selected)
        self.tree_lib.itemDoubleClicked.connect(self.on_explorer_double_clicked)
        v.addWidget(self.tree_lib, 1)
        tip = QLabel("单击元素 → 右侧看勾选情况；双击 → 在编辑窗口打开")
        tip.setObjectName("lbl_hint")
        v.addWidget(tip)
        return panel

    def _build_detail_panel(self) -> QWidget:
        """右栏：选中元素的基本信息 + 层级勾选情况。"""
        panel = QGroupBox("元素详情")
        v = QVBoxLayout(panel)
        self.lbl_detail = QLabel("在左侧选择一个元素查看它的标签勾选情况；双击可在编辑窗口打开。")
        self.lbl_detail.setWordWrap(True)
        self.lbl_detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.lbl_detail)

        self.tree_detail = QTreeWidget()
        self.tree_detail.setAlternatingRowColors(True)
        self.tree_detail.setHeaderLabels(["层级 / 启用规则", "方式", "值"])
        self.tree_detail.setColumnWidth(0, 220)
        self.tree_detail.setColumnWidth(1, 80)
        v.addWidget(self.tree_detail, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_edit_ele = QPushButton("在编辑窗口打开 ...")
        self.btn_edit_ele.setEnabled(False)
        self.btn_edit_ele.setToolTip("带着该元素的规则打开编辑窗口：可统计、验证、修改后保存")
        self.btn_edit_ele.clicked.connect(self.on_edit_current)
        row.addWidget(self.btn_edit_ele)
        v.addLayout(row)
        return panel

    def _busy(self, text: str) -> bool:
        """耗时操作前给反馈：状态栏文字 + 等待光标。

        CDP 调用是同步阻塞的，这里 processEvents 让界面先刷一帧；但期间用户可能
        再点一次按钮，所以用 _busy_flag 挡住重入。返回 False 表示当前正忙。
        """
        if self._busy_flag:
            return False
        self._busy_flag = True
        self.statusBar().showMessage(text)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        # 只刷新绘制、不处理用户输入：否则 processEvents 期间用户的再次点击
        # 会被立刻执行，造成重入（连点两下"连接"会跑两遍）
        QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
        return True

    def _unbusy(self) -> None:
        if not self._busy_flag:
            return
        self._busy_flag = False
        QApplication.restoreOverrideCursor()

    # ---------------- 启动浏览器 ----------------
    def on_launch_chrome(self) -> None:
        try:
            port = int(self.ed_port.text().strip())
        except ValueError:
            QMessageBox.warning(self, "端口无效", "端口必须是数字")
            return
        dlg = ChromeLaunchDialog(self, port)
        if dlg.exec_() != QDialog.Accepted:
            return
        cmd = dlg.build_command()
        if not cmd[0] or not os.path.exists(cmd[0]):
            QMessageBox.warning(self, "路径无效", "请先指定浏览器可执行文件的完整路径。")
            return
        try:
            subprocess.Popen(cmd, shell=False,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as exc:
            QMessageBox.critical(self, "启动失败", str(exc))
            return
        host = self.ed_host.text().strip() or "127.0.0.1"
        self._port_wait = {"host": host, "port": port, "end": time.time() + 30.0}
        self._port_timer.start()
        self.btn_launch.setEnabled(False)
        self.statusBar().showMessage(f"已启动浏览器，正在等调试端口 {port} 就绪 ...")

    def _check_port_ready(self) -> None:
        """定时器轮询端口（同步等待会把界面冻住十几秒）。"""
        info = self._port_wait
        if not info:
            self._port_timer.stop()
            return
        try:
            pages = CdpClient.list_pages(info["host"], info["port"])
        except Exception:
            if time.time() > info["end"]:
                self._port_timer.stop()
                self._port_wait = None
                self.btn_launch.setEnabled(True)
                QMessageBox.warning(
                    self, "端口未就绪",
                    f"30 秒内没能连上 {info['host']}:{info['port']}。\n\n"
                    "常见原因：浏览器路径不对、端口被占用，"
                    "或该用户数据目录已被另一个实例占用导致新进程直接退出了。")
            return
        self._port_timer.stop()
        self._port_wait = None
        self.btn_launch.setEnabled(True)
        self.statusBar().showMessage(f"调试端口 {info['port']} 已就绪，发现 {len(pages)} 个页面")
        self._reload_pages()

    # ---------------- 连接 / 刷新 ----------------
    def on_connect(self) -> None:
        self._reload_pages()

    def on_refresh_pages(self) -> None:
        """重新枚举页面列表（比如刚开了新标签页）。当前页面还在就保持连接不重连。"""
        self._reload_pages()

    def _reload_pages(self) -> None:
        host = self.ed_host.text().strip() or "127.0.0.1"
        try:
            port = int(self.ed_port.text().strip())
        except ValueError:
            QMessageBox.warning(self, "端口无效", "端口必须是数字")
            return
        if not self._busy(f"正在读取 {host}:{port} 的页面列表 ..."):
            return
        try:
            pages = CdpClient.list_pages(host, port)
        except Exception as exc:
            self._unbusy()
            QMessageBox.critical(self, "连接失败",
                                 f"无法访问 http://{host}:{port}/json\n{exc}\n\n"
                                 f"请确认浏览器以该参数启动：\n"
                                 f"--remote-debugging-port={port} --remote-allow-origins=*")
            return
        if not pages:
            self._unbusy()
            QMessageBox.warning(self, "没有页面", "该端口下没有可调试的页面标签。")
            return

        current_id = (self.cdp.current or {}).get("id")
        keep = 0
        self.cb_pages.blockSignals(True)
        self.cb_pages.clear()
        for i, p in enumerate(pages):
            title = (p.get("title") or "")[:36]
            url = (p.get("url") or "")[:80]
            self.cb_pages.addItem(f"{title}  |  {url}", p)
            if current_id and p.get("id") == current_id:
                keep = i                      # 当前连着的页面还在，保持选中
        self.cb_pages.setCurrentIndex(keep)
        self.cb_pages.blockSignals(False)
        self._unbusy()
        self.statusBar().showMessage(f"页面列表已刷新：共 {len(pages)} 个页面")
        self._connect_selected()              # 内部判断是否同一个页面，不会无谓重连

    def on_page_changed(self, _index: int) -> None:
        """下拉框换页面时重新连接（旧连接先断开）。"""
        if self.cb_pages.currentData():
            self._connect_selected()

    def _connect_selected(self) -> None:
        tab = self.cb_pages.currentData()
        if not tab:
            self._unbusy()
            return
        # 已经是这个页面就别重连了：WebSocket 握手 + CDP 往返是实打实的开销。
        # 但要确认连接还活着——页面关掉后 current 仍在，只比 id 会"连"到一个死会话。
        if self.cdp.alive() and (self.cdp.current or {}).get("id") == tab.get("id"):
            self._unbusy()
            self._set_pick_enabled(True)
            self.statusBar().showMessage(f"已连接：{tab.get('title', '')}")
            return
        try:
            self.cdp.connect(self.ed_host.text().strip() or "127.0.0.1",
                             int(self.ed_port.text().strip()), tab)
        except Exception as exc:
            self._unbusy()
            QMessageBox.critical(self, "连接失败", str(exc))
            return
        self._unbusy()
        self._set_pick_enabled(True)
        self.statusBar().showMessage(f"已连接：{tab.get('title', '')}")

    def _set_pick_enabled(self, enabled: bool) -> None:
        """两种拾取入口（原生 / 截图）的可用状态总是一致。"""
        self.btn_pick.setEnabled(enabled)
        self.btn_shot.setEnabled(enabled)

    def _set_pick_active(self, active: bool) -> None:
        """拾取中视觉态：按钮橙底“停止拾取”，空闲恢复常规外观。"""
        self.btn_pick.setProperty("active", "true" if active else "false")
        repolish(self.btn_pick)

    # ---------------- 拾取 ----------------
    def _on_cdp_closed(self, msg: str = "") -> None:
        """连接已断开：退出拾取状态并提示重连，而不是让界面卡在"停止拾取"上。"""
        self.timer.stop()
        self.btn_pick.setText("开始拾取")
        self._set_pick_active(False)
        self._set_pick_enabled(False)
        self.statusBar().showMessage(msg or "浏览器连接已断开，请刷新页面列表后重新连接")

    def on_pick(self) -> None:
        if self.timer.isActive():
            self.timer.stop()
            self.cdp.stop_pick()                 # 断线时静默，不再抛异常
            self.btn_pick.setText("开始拾取")
            self._set_pick_active(False)
            if not self.cdp.alive():
                self._on_cdp_closed()
                return
            self.statusBar().showMessage("已停止拾取")
            return
        if not self._busy("正在进入拾取模式 ..."):
            return
        try:
            self.cdp.start_pick()
        except CdpClosed as exc:
            self._unbusy()
            self._on_cdp_closed(str(exc))
            return
        except (CdpError, CdpTimeout) as exc:
            # 命令被 Chrome 拒绝/超时：一定不能继续装成"拾取中"，否则界面提示
            # "请在浏览器中点击"，而浏览器那边根本没进检查模式。
            self._unbusy()
            QMessageBox.critical(self, "拾取失败",
                                 f"{exc}\n\n如果浏览器是刚启动的，请先点“连接”"
                                 f"刷新页面列表再试。")
            return
        except Exception as exc:
            self._unbusy()
            QMessageBox.critical(self, "拾取失败", str(exc))
            return
        self._unbusy()
        self.timer.start()
        self.btn_pick.setText("停止拾取")
        self._set_pick_active(True)
        self.statusBar().showMessage("请在浏览器中点击目标元素（ESC 取消）")

    def on_poll(self) -> None:
        try:
            node = self.cdp.poll_pick()
            if node is None:
                return
            self.timer.stop()
            self.btn_pick.setText("开始拾取")
            self._set_pick_active(False)
            if node == PICK_CLOSED:
                self._on_cdp_closed("浏览器连接已断开（页面被关闭？），拾取已停止")
                return
            self.statusBar().showMessage("正在读取元素信息 ...")
            self.cdp.stop_pick()
            if node == -1:
                self.statusBar().showMessage("已取消拾取（ESC）")
                return
            try:
                info = self.cdp.capture(node)
            except CdpClosed as exc:
                self._on_cdp_closed(str(exc))
                return
            except (CdpError, CdpTimeout) as exc:
                self.statusBar().showMessage(f"读取元素失败：{exc}")
                return
            if not info:
                self.statusBar().showMessage("读取元素失败，请重试")
                return
            self.statusBar().showMessage(
                f"已捕获 <{info.get('tag_name')}>，共 {len(info.get('node_path') or [])} 层；"
                f"在编辑窗口勾选标签，验证后保存")
            self._open_editor(new_info=info)
        except Exception as exc:  # noqa: BLE001
            # 兜底：槽内未捕获异常会让 PyQt5 直接 abort 进程（整个程序闪退）
            self.timer.stop()
            self.btn_pick.setText("开始拾取")
            QMessageBox.critical(self, "拾取处理异常", str(exc))

    def on_shot_pick(self) -> None:
        """截图拾取：给"窗口在屏幕外/被挡住/后台标签"准备的入口。

        原生拾取要求 Chrome 窗口可见且有真实鼠标事件，这里换成在截图上点选，
        命中靠 DOM.getNodeForLocation，页面 hidden 也能用。
        """
        if not self.cdp.alive():
            QMessageBox.warning(self, "未连接", "先连接一个页面再拾取。")
            return
        if self._shot is None:
            self._shot = ShotPickDialog(self, self.cdp)
            self._shot.picked.connect(self.on_shot_picked)
        self._shot.show()
        self._shot.raise_()
        self._shot.activateWindow()
        self._shot.refresh()

    def on_shot_picked(self, info: dict) -> None:
        self.statusBar().showMessage(
            f"已捕获 <{info.get('tag_name')}>，共 {len(info.get('node_path') or [])} 层；"
            f"在编辑窗口勾选标签，验证后保存")
        self._open_editor(new_info=info)

    # ---------------- 资源管理器（分组 → 元素） ----------------
    def _find_item(self, group: str, name: str) -> dict | None:
        for e in self._lib_items:
            if (str(e.get("group_name") or "main_page") == group
                    and str(e.get("name") or "") == name):
                return e
        return None

    def _reload_explorer(self, select: tuple | None = None) -> None:
        """重建资源管理器树：分组像文件夹（可展开/折叠），组下是元素名。"""
        self._loading_explorer = True
        try:
            self.tree_lib.clear()
            groups: dict = {}
            for e in self._lib_items:
                groups.setdefault(str(e.get("group_name") or "main_page"), []).append(e)
            names = sorted(set(groups) | self._extra_groups)
            if not names:
                tip = QTreeWidgetItem(["(库为空 —— 拾取元素后保存即出现在这里)", "", ""])
                tip.setForeground(0, QColor(150, 150, 150))
                tip.setFlags(Qt.NoItemFlags)
                self.tree_lib.addTopLevelItem(tip)
            for gname in names:
                els = groups.get(gname, [])
                top = QTreeWidgetItem([gname, f"{len(els)} 个" if els else "空", ""])
                font = top.font(0)
                font.setBold(True)
                top.setFont(0, font)
                top.setData(0, Qt.UserRole, ("group", gname))
                top.setToolTip(0, f"分组 {gname}：{len(els)} 个元素")
                self.tree_lib.addTopLevelItem(top)
                for e in sorted(els, key=lambda x: str(x.get("name") or "")):
                    name = str(e.get("name") or "")
                    child = QTreeWidgetItem([name, str(e.get("tag_name") or ""),
                                             str(e.get("target_page") or "")])
                    child.setData(0, Qt.UserRole, ("element", gname, name))
                    child.setToolTip(0, name)
                    child.setToolTip(2, str(e.get("target_page") or ""))
                    top.addChild(child)
                top.setExpanded(True)
            self._select_in_explorer(select)
        finally:
            self._loading_explorer = False
        # 重建期间事件被屏蔽，这里补一次选中 → 刷新右侧详情
        cur = self.tree_lib.currentItem()
        if cur is not None:
            self.on_explorer_selected(cur, None)

    def _select_in_explorer(self, select: tuple | None) -> None:
        """按 ("group", g) / ("element", g, n) 恢复选中。"""
        if not select:
            return
        for i in range(self.tree_lib.topLevelItemCount()):
            top = self.tree_lib.topLevelItem(i)
            ref = top.data(0, Qt.UserRole) or ()
            if select[0] == "group" and len(ref) > 1 and ref[1] == select[1]:
                self.tree_lib.setCurrentItem(top)
                return
            if select[0] == "element":
                for j in range(top.childCount()):
                    child = top.child(j)
                    cref = child.data(0, Qt.UserRole) or ()
                    if len(cref) > 2 and cref[1] == select[1] and cref[2] == select[2]:
                        self.tree_lib.setCurrentItem(child)
                        return

    def on_explorer_selected(self, current: QTreeWidgetItem, _previous) -> None:
        """左栏选中变化 → 右侧展示该元素的标签勾选情况。"""
        if self._loading_explorer or current is None:
            return
        ref = current.data(0, Qt.UserRole) or ()
        if not ref:
            return
        if ref[0] == "group":
            self._clear_detail(f"分组 {ref[1]}：{current.text(1)}。展开可看到组内元素，"
                               "双击元素可在编辑窗口打开。")
            return
        item = self._find_item(ref[1], ref[2])
        if item is None:
            self._clear_detail("")
            return
        self._show_detail(item)

    def on_explorer_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        """双击元素 → 在编辑窗口打开（可查看/修改勾选并保存）。"""
        ref = item.data(0, Qt.UserRole) or ()
        if len(ref) > 2 and ref[0] == "element":
            target = self._find_item(ref[1], ref[2])
            if target is not None:
                self._open_editor(item=target)

    def _show_detail(self, item: dict) -> None:
        """右侧详情：基本信息 + 层级勾选情况（层 → 启用的规则）。"""
        self._current_item = item
        name = str(item.get("name") or "")
        group = str(item.get("group_name") or "main_page")
        self.lbl_detail.setText(
            f"<b>{name}</b>　分组：{group}<br>"
            f"标签：&lt;{item.get('tag_name', '')}&gt;　"
            f"页面：{str(item.get('target_page') or '')[:90]}<br>"
            f"xpath：{item.get('xpath', '')}")
        self.lbl_detail.setToolTip(str(item.get("outer_html") or "")[:1000])

        self.tree_detail.clear()
        node_path = item.get("node_path") or []
        checked = {int(x) for x in (item.get("checked_nodes") or [])
                   if isinstance(x, (int, float))}
        rules = item.get("node_match_rules") or {}
        for i, node in enumerate(node_path):
            mark = "✓" if i in checked else "✗"
            label = f"{mark} {i} <{node.get('tag', '')}>"
            attrs = node.get("attributes") or {}
            if attrs.get("id"):
                label += f"#{attrs['id']}"
            top = QTreeWidgetItem([label, "", ""])
            font = top.font(0)
            if i in checked:
                font.setBold(True)
            top.setFont(0, font)
            self.tree_detail.addTopLevelItem(top)
            hit = 0
            for k, spec in (rules.get(str(i)) or {}).items():
                if not isinstance(spec, (list, tuple)) or len(spec) < 3 or not spec[2]:
                    continue
                top.addChild(QTreeWidgetItem(["　" + str(k), str(spec[0]), str(spec[1])]))
                hit += 1
            if not hit:
                tip = "　（未参与定位）" if i not in checked else "　（按 tag 收窄，无启用标签）"
                child = QTreeWidgetItem([tip, "", ""])
                child.setForeground(0, QColor(150, 150, 150))
                top.addChild(child)
            top.setExpanded(True)
        self.btn_edit_ele.setEnabled(True)

    def _clear_detail(self, hint: str) -> None:
        self._current_item = None
        self.tree_detail.clear()
        self.btn_edit_ele.setEnabled(False)
        self.lbl_detail.setText(hint)

    def on_edit_current(self) -> None:
        """“在编辑窗口打开 ...”按钮：编辑当前选中的元素。"""
        if self._current_item is None:
            QMessageBox.information(self, "先选元素", "请在左栏选中一个元素。")
            return
        self._open_editor(item=self._current_item)

    # ---------------- 库读写与维护 ----------------
    def group_names(self) -> list:
        """当前库的全部分组（含会话内新建的空分组），始终带 main_page。"""
        groups = {str(e.get("group_name") or "main_page") for e in self._lib_items}
        groups |= self._extra_groups
        groups.add("main_page")
        return sorted(groups)

    def read_library(self) -> list:
        """读当前库文件（未打开时返回空列表）。"""
        if not self._lib_path:
            return []
        return self._load_lib(self._lib_path)

    def _write_library(self, items: list, status: str = "",
                       select: tuple | None = None) -> list:
        """备份 + 写回当前库，并全局刷新（资源管理器/详情/总览窗/编辑器的分组下拉）。"""
        if not self._lib_path:
            raise RuntimeError("尚未打开元素库文件")
        if os.path.exists(self._lib_path):
            shutil.copy2(self._lib_path, self._lib_path + ".bak")
        with open(self._lib_path, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=4)
        self._lib_items = items
        self._reload_explorer(select)
        self._refresh_viewer_if_open()
        self._safe_refresh_editor_groups()
        if status:
            self.statusBar().showMessage(f"{status}（共 {len(items)} 条）")
        return items

    def _safe_refresh_editor_groups(self) -> None:
        """刷新编辑器的分组下拉，但对悬垂引用免疫。

        编辑器带 WA_DeleteOnClose：窗口销毁后 Python 侧引用可能还留着，
        访问其方法会抛 RuntimeError（wrapped C/C++ object has been deleted）。
        这类异常发生在库文件已写回之后，若任其逃出会把一次成功的删除/保存
        误报成失败——这里就地注销引用并吞掉异常。
        """
        if self._editor is None:
            return
        try:
            if self._editor.isVisible():
                self._editor._refresh_group_items()
        except RuntimeError:
            self._editor = None

    def upsert_item(self, item: dict, old: tuple | None = None) -> list:
        """新增/更新元素。old=(group, name)：先把旧身份移除（支持重命名/换分组）。"""
        name = str(item.get("name") or "")
        group = str(item.get("group_name") or "main_page")
        items = self.read_library()

        def same(entry: dict, target_name: str, target_group: str) -> bool:
            return (str(entry.get("name") or "") == target_name
                    and str(entry.get("group_name") or "main_page") == target_group)

        items = [e for e in items if not same(e, name, group)]
        if old and (old[1], old[0]) != (name, group):
            items = [e for e in items if not same(e, old[1], old[0])]
        items.append(item)
        self._extra_groups.discard(group)
        return self._write_library(items, f"已写入 [{group}] {name}",
                                   select=("element", group, name))

    def delete_item(self, name: str, group: str) -> list:
        items = [e for e in self.read_library()
                 if not (str(e.get("name") or "") == name
                         and str(e.get("group_name") or "main_page") == group)]
        return self._write_library(items, f"已删除 [{group}] {name}")

    def rename_item(self, name: str, group: str, new_name: str) -> list:
        items = self.read_library()
        for e in items:
            if (str(e.get("name") or "") == name
                    and str(e.get("group_name") or "main_page") == group):
                e["name"] = new_name
        return self._write_library(items, f"已重命名 {name} → {new_name}",
                                   select=("element", group, new_name))

    def delete_group(self, group: str) -> list:
        items = [e for e in self.read_library()
                 if str(e.get("group_name") or "main_page") != group]
        self._extra_groups.discard(group)
        return self._write_library(items, f"已删除分组 {group}")

    def on_new_group(self) -> None:
        """新建一个空分组（先存在于会话里，保存进第一个元素后写入文件）。"""
        if not self._lib_path:
            QMessageBox.information(self, "未打开元素库", "请先打开或新建一个元素库文件。")
            return
        text, ok = QInputDialog.getText(self, "新建分组", "分组名：")
        text = (text or "").strip()
        if not ok or not text:
            return
        if text in self.group_names():
            QMessageBox.information(self, "已存在", f"分组 {text} 已存在。")
            return
        self._extra_groups.add(text)
        self._reload_explorer(("group", text))
        self.statusBar().showMessage(f"已新建空分组 {text}（保存第一个元素后写入文件）")

    def _current_group(self) -> tuple | None:
        """当前选中项所属分组：(组名, 组内元素数)；未选中返回 None。"""
        cur = self.tree_lib.currentItem()
        if cur is None:
            return None
        ref = cur.data(0, Qt.UserRole) or ()
        if len(ref) < 2:
            return None
        group = str(ref[1])
        count = sum(1 for e in self._lib_items
                    if str(e.get("group_name") or "main_page") == group)
        return group, count

    def on_delete_group(self) -> None:
        """删除分组 = 连同组内元素一起从文件移除（会确认）。"""
        info = self._current_group()
        if info is None:
            QMessageBox.information(self, "先选分组", "请在左栏选中一个分组（或组内元素）。")
            return
        group, count = info
        if count and QMessageBox.question(
                self, "删除分组",
                f"分组 {group} 下有 {count} 个元素，会一并删除并直接写回文件。\n\n继续？"
        ) != QMessageBox.Yes:
            return
        try:
            self.delete_group(group)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "删除失败", str(exc))

    def on_rename_element(self) -> None:
        if self._current_item is None:
            QMessageBox.information(self, "先选元素", "请在左栏选中一个元素。")
            return
        old = str(self._current_item.get("name") or "")
        group = str(self._current_item.get("group_name") or "main_page")
        text, ok = QInputDialog.getText(self, "重命名元素", "新的元素名：", text=old)
        text = (text or "").strip()
        if not ok or not text or text == old:
            return
        if self._find_item(group, text) is not None:
            QMessageBox.warning(self, "重名", f"分组 {group} 下已有名为 {text} 的元素。")
            return
        try:
            self.rename_item(old, group, text)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "重命名失败", str(exc))

    def on_delete_element(self) -> None:
        if self._current_item is None:
            QMessageBox.information(self, "先选元素", "请在左栏选中一个元素。")
            return
        name = str(self._current_item.get("name") or "")
        group = str(self._current_item.get("group_name") or "main_page")
        if QMessageBox.question(
                self, "删除元素",
                f"删除 [{group}] {name}？会直接写回文件。") != QMessageBox.Yes:
            return
        try:
            self.delete_item(name, group)
        except Exception as exc:  # noqa: BLE001
            # 文件被占用/权限问题等都会在这里抛出；异常出槽 = PyQt5 abort 进程
            QMessageBox.critical(self, "删除失败", str(exc))

    def on_refresh_library(self) -> None:
        """重新从磁盘读库（文件可能被外部改过）。"""
        if not self._lib_path:
            QMessageBox.information(self, "未打开元素库", "请先打开或新建一个元素库文件。")
            return
        try:
            items = self.read_library()
        except Exception as exc:
            QMessageBox.critical(self, "读取失败", str(exc))
            return
        self._lib_items = items
        self._extra_groups = set()
        self._reload_explorer()
        self._refresh_viewer_if_open()
        self.statusBar().showMessage(
            f"已刷新：{len(items)} 条元素 / {len(self.group_names())} 个分组")

    # ---------------- 编辑窗口 ----------------
    def _open_editor(self, new_info: dict | None = None, item: dict | None = None) -> None:
        """打开/复用编辑窗口：new_info=新捕获；item=库中已有元素。

        构建/装载数据的异常不允许逃出槽函数——PyQt5 会因槽内未捕获异常直接
        abort 进程（整个程序闪退），这里降级为错误弹窗并复位编辑器引用。
        """
        if self._editor is None:
            try:
                self._editor = ElementEditorDialog(self)
            except Exception as exc:  # noqa: BLE001
                self._editor = None
                QMessageBox.critical(self, "编辑窗口打开失败", f"初始化失败：{exc}")
                return
        try:
            if new_info is not None:
                self._editor.load_new(new_info)
            elif item is not None:
                self._editor.load_saved(item)
        except Exception as exc:  # noqa: BLE001
            try:
                self._editor.close()
            except Exception:
                pass
            self._editor = None
            QMessageBox.critical(
                self, "编辑窗口打开失败",
                f"{exc}\n\n已丢弃本次装载内容；如反复出现，请记录操作步骤反馈排查。")
            return
        self._editor.show()
        self._editor.raise_()
        self._editor.activateWindow()

    # ---------------- 元素库（打开 / 新建 / 查看 / 恢复） ----------------
    def _set_library(self, path: str, items: list) -> None:
        """把某个元素库设为当前维护目标：路径上屏 + 重建资源管理器与详情。"""
        self._lib_path = path
        self._lib_items = items
        self._extra_groups = set()
        self.ed_lib.setText(path)
        self.ed_lib.setToolTip(path)
        self._reload_explorer()
        self._clear_detail("在左侧选择一个元素查看它的标签勾选情况；双击可在编辑窗口打开。")
        self._refresh_viewer_if_open()
        self._safe_refresh_editor_groups()

    def _refresh_viewer_if_open(self) -> None:
        if self._viewer is not None and self._viewer.isVisible() and self._lib_path:
            self._viewer.load(self._lib_path, self._lib_items)

    def on_open_library(self) -> None:
        """打开已有元素库：之后的保存都写回它，旧元素原样保留。"""
        start = os.path.dirname(self._lib_path) if self._lib_path else HERE
        path, _ = QFileDialog.getOpenFileName(
            self, "打开元素库", start, "JSON 元素库 (*.json)")
        if not path:
            return
        try:
            items = self._load_lib(path)
        except Exception as exc:
            QMessageBox.critical(self, "打开失败", str(exc))
            return
        self._set_library(path, items)
        save_launch_config({"library_path": path})
        self.statusBar().showMessage(
            f"已打开元素库：{os.path.basename(path)}"
            f"（{len(items)} 条元素 / {len(self.group_names())} 个分组）")

    def on_new_library(self) -> None:
        """新建（或接管）一个元素库文件并设为当前维护目标。"""
        start = os.path.dirname(self._lib_path) if self._lib_path else HERE
        # 注：选中已存在的文件是“接管”（读入继续维护），不会清空，
        # 所以禁掉了原生“是否替换”确认，避免误导
        path, _ = QFileDialog.getSaveFileName(
            self, "新建元素库", os.path.join(start, "element_library.json"),
            "JSON 元素库 (*.json)", options=QFileDialog.DontConfirmOverwrite)
        if not path:
            return
        try:
            if os.path.exists(path):
                items = self._load_lib(path)      # 已存在就当“打开”接管，不清空
            else:
                items = []
                with open(path, "w", encoding="utf-8") as f:
                    json.dump([], f)
        except Exception as exc:
            QMessageBox.critical(self, "新建失败", str(exc))
            return
        self._set_library(path, items)
        save_launch_config({"library_path": path})
        self.statusBar().showMessage(
            f"已新建元素库：{os.path.basename(path)}"
            f"（{len(items)} 条元素 / {len(self.group_names())} 个分组）")

    def on_view_library(self) -> None:
        """打开（或复用）总览窗口，按分组展示当前元素库里的已有元素。"""
        if not self._lib_path:
            QMessageBox.information(
                self, "未打开元素库",
                "请先点“打开 ...”选择要维护的 json 文件。")
            return
        try:
            items = self._load_lib(self._lib_path)
        except Exception as exc:
            QMessageBox.critical(self, "读取失败", str(exc))
            return
        self._lib_items = items
        self._show_viewer(items)

    def _show_viewer(self, items: list) -> None:
        """显示总览窗口并刷新数据（窗口只建一个，反复查看时复用）。"""
        if not self._lib_path:
            return
        if self._viewer is None:
            self._viewer = LibraryViewerDialog(self)
        self._viewer.load(self._lib_path, items)
        self._viewer.show()
        self._viewer.raise_()
        self._viewer.activateWindow()

    def _restore_library(self) -> None:
        """启动时恢复上次维护的元素库，省得每次重选文件。"""
        path = str(load_launch_config().get("library_path") or "")
        if not path or not os.path.exists(path):
            return
        try:
            items = self._load_lib(path)
        except Exception as exc:
            self.statusBar().showMessage(f"上次的元素库读取失败：{exc}")
            return
        self._set_library(path, items)
        self.statusBar().showMessage(
            f"已恢复元素库：{os.path.basename(path)}"
            f"（{len(items)} 条元素 / {len(self.group_names())} 个分组）")

    # ---------------- 元素库文件读写 ----------------
    @staticmethod
    def _load_lib(path: str) -> list:
        if not os.path.exists(path):
            return []
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as exc:
            raise RuntimeError(f"元素库解析失败，为免覆盖已中止：{exc}")
        if not isinstance(data, list):
            raise RuntimeError("元素库顶层不是数组，为免覆盖已中止")
        return data

    # ---------------- 关闭 ----------------
    def closeEvent(self, event) -> None:
        self.timer.stop()
        self._port_timer.stop()
        try:
            self.cdp.stop_pick()
            self.cdp.clear_marks()
        except Exception:
            pass
        self.cdp.close()
        super().closeEvent(event)



