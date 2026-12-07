"""元素编辑对话框：层级勾选 → 标签规则 → 匹配统计与标记 → 验证操作 → 保存。"""
from __future__ import annotations

import time
import uuid
from typing import TYPE_CHECKING

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QMessageBox, QPushButton, QSplitter, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ..cdp_client import CdpClosed, CdpError, CdpTimeout
from ..constants import MATCH_TYPES
from .library_viewer import info_from_item
from .theme import repolish
if TYPE_CHECKING:
    from .main_window import CaptureWindow


class ElementEditorDialog(QDialog):
    """元素编辑窗口：层级勾选 → 标签规则 → 统计/高亮核对 → 验证操作 → 保存。

    数据源 self.info：新捕获来自 CDP 采集；编辑已有元素由 info_from_item 还原。
    UI 只是 layer_rules / layer_checked 的视图，切换层级不会丢编辑。
    """

    def __init__(self, main: "CaptureWindow") -> None:
        super().__init__(main)
        self.main = main
        self.info: dict | None = None
        self._source = "new"                 # "new" = 刚捕获；"saved" = 来自元素库
        self._old_ref: tuple | None = None   # 编辑已有元素时的原身份 (group, name)
        self._base_id = ""                   # 编辑已有元素时保留原 id
        self.layer_rules: dict = {}
        self.layer_checked: set = set()
        self.cur_layer: int | None = None
        self._loading = False
        self._last_samples: list = []

        self._marks_on = False               # 页面上当前是否已画着匹配标记

        self.setWindowTitle("元素编辑")
        self.resize(1120, 720)
        # 关闭即销毁：主窗 _editor 引用会在 closeEvent 里清掉，
        # 下次拾取/打开时重新建一个，避免积累隐藏窗口
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self._build_ui()

    # ---------------- 界面 ----------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        head = QHBoxLayout()
        head.addWidget(QLabel("元素名"))
        self.ed_name = QLineEdit()
        self.ed_name.setMinimumWidth(240)
        head.addWidget(self.ed_name)
        head.addWidget(QLabel("分组"))
        self.cb_group = QComboBox()
        self.cb_group.setEditable(True)
        self.cb_group.setInsertPolicy(QComboBox.NoInsert)
        self.cb_group.setFixedWidth(170)
        self.cb_group.setToolTip("元素归入的分组（运行时用 find_group_name 过滤）；"
                                 "可下拉选已有分组，也可直接输入新分组名")
        self.cb_group.setEditText("main_page")
        head.addWidget(self.cb_group)
        self.lbl_source = QLabel("新捕获")
        self.lbl_source.setObjectName("lbl_source")
        head.addWidget(self.lbl_source)
        head.addStretch(1)
        root.addLayout(head)

        splitter = QSplitter(Qt.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(QLabel("元素层级（勾选 = 参与定位 → checked_nodes）"))
        self.tree_layers = QTreeWidget()
        self.tree_layers.setAlternatingRowColors(True)
        self.tree_layers.setHeaderLabels(["层级", "index", "兄弟", "文本"])
        self.tree_layers.setColumnWidth(0, 150)
        self.tree_layers.setColumnWidth(1, 46)
        self.tree_layers.setColumnWidth(2, 46)
        self.tree_layers.itemChanged.connect(self.on_layer_item_changed)
        self.tree_layers.currentItemChanged.connect(self.on_layer_current_changed)
        lv.addWidget(self.tree_layers, 3)
        lv.addWidget(QLabel("匹配样本（点击一行 → 在浏览器里高亮）"))
        self.lst_hits = QListWidget()
        self.lst_hits.setAlternatingRowColors(True)
        self.lst_hits.currentRowChanged.connect(self.on_hit_selected)
        lv.addWidget(self.lst_hits, 2)
        splitter.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        head2 = QHBoxLayout()
        self.lbl_layer = QLabel("点击左侧任一层级，这里显示它可用的标签")
        f = QFont()
        f.setBold(True)
        self.lbl_layer.setFont(f)
        head2.addWidget(self.lbl_layer)
        head2.addStretch(1)
        self.btn_all = QPushButton("全部取消")
        self.btn_all.clicked.connect(self.on_uncheck_all)
        head2.addWidget(self.btn_all)
        self.btn_reco = QPushButton("恢复推荐")
        self.btn_reco.clicked.connect(self.on_restore_recommend)
        head2.addWidget(self.btn_reco)
        rv.addLayout(head2)
        self.tree_rules = QTreeWidget()
        self.tree_rules.setAlternatingRowColors(True)
        self.tree_rules.setHeaderLabels(["标签", "匹配方式", "值"])
        self.tree_rules.setColumnWidth(0, 140)
        self.tree_rules.setColumnWidth(1, 90)
        self.tree_rules.itemChanged.connect(self.on_rule_item_changed)
        self.tree_rules.itemDoubleClicked.connect(self.on_rule_double_clicked)
        rv.addWidget(self.tree_rules, 1)
        rv.addWidget(QLabel("提示：勾选框决定该标签是否参与匹配；"
                            "双击“匹配方式”循环切换 等于/包含/正则；双击“值”直接编辑"))
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 4)
        root.addWidget(splitter, 1)

        # 统计行
        row_count = QHBoxLayout()
        self.btn_count = QPushButton("统计匹配数量")
        self.btn_count.clicked.connect(self.on_count)
        row_count.addWidget(self.btn_count)
        self.btn_flash = QPushButton("标记全部匹配")
        self.btn_flash.setToolTip("在网页里同时标出全部匹配元素：橙色框 + 左上角序号（最多 100 个），"
                                  "滚动/缩放时跟随；再点一次清除")
        self.btn_flash.clicked.connect(self.on_flash_all)
        row_count.addWidget(self.btn_flash)
        self.lbl_result = QLabel("未统计")
        self.lbl_result.setProperty("state", "none")
        row_count.addWidget(self.lbl_result)
        row_count.addStretch(1)
        root.addLayout(row_count)

        # 验证操作行
        row_act = QHBoxLayout()
        row_act.addWidget(QLabel("验证操作"))
        self.btn_click = QPushButton("点击元素")
        self.btn_click.setToolTip("对首个匹配元素执行 click()，看页面反应是否正确")
        self.btn_click.clicked.connect(self.on_click_element)
        row_act.addWidget(self.btn_click)
        self.btn_text = QPushButton("读取文本")
        self.btn_text.setToolTip("读取首个匹配元素的 innerText")
        self.btn_text.clicked.connect(self.on_read_text)
        row_act.addWidget(self.btn_text)
        self.ed_input = QLineEdit()
        self.ed_input.setPlaceholderText("要写入的文本")
        row_act.addWidget(self.ed_input, 1)
        self.btn_input = QPushButton("写入文本")
        self.btn_input.setToolTip("对首个匹配元素设置 value 并派发 input/change 事件"
                                  "（对输入框类元素有效）")
        self.btn_input.clicked.connect(self.on_write_text)
        row_act.addWidget(self.btn_input)
        root.addLayout(row_act)

        self.ed_action_result = QLineEdit()
        self.ed_action_result.setReadOnly(True)
        self.ed_action_result.setPlaceholderText("验证操作的结果会显示在这里")
        root.addWidget(self.ed_action_result)

        # 保存行
        row_save = QHBoxLayout()
        hint = QLabel("保存会写回主窗口打开的元素库文件（同分组同名则更新）")
        hint.setObjectName("lbl_hint")
        row_save.addWidget(hint)
        row_save.addStretch(1)
        self.btn_save = QPushButton("保存到元素库")
        self.btn_save.setObjectName("btn_primary")
        self.btn_save.clicked.connect(self.on_save)
        row_save.addWidget(self.btn_save)
        btn_close = QPushButton("关闭")
        btn_close.setObjectName("btn_secondary")
        btn_close.clicked.connect(self.close)
        row_save.addWidget(btn_close)
        root.addLayout(row_save)

    # ---------------- 装载数据 ----------------
    def load_new(self, info: dict) -> None:
        """拾取到新元素：重建全部状态。分组保留上次选择，方便连续录同一页元素。"""
        self.info = info
        self._source = "new"
        self._old_ref = None
        self._base_id = ""
        self._fill(info)
        self._refresh_group_items()
        self._update_header()

    def load_saved(self, item: dict) -> None:
        """编辑元素库里已有的元素（双击库中元素）。"""
        info = info_from_item(item)
        self.info = info
        self._source = "saved"
        self._old_ref = (str(item.get("group_name") or "main_page"),
                         str(item.get("name") or ""))
        self._base_id = str(item.get("id") or "")
        self._fill(info, keep_name=True)
        self.ed_name.setText(self._old_ref[1])
        self._refresh_group_items(self._old_ref[0])
        self._update_header()

    def _refresh_group_items(self, current: str | None = None) -> None:
        """用主窗口库里的分组刷新下拉框。"""
        current = current or self.cb_group.currentText().strip() or "main_page"
        groups = self.main.group_names()
        self.cb_group.clear()
        self.cb_group.addItems(groups)
        if current not in groups:
            self.cb_group.insertItem(0, current)
        self.cb_group.setCurrentText(current)

    def _set_result(self, text: str, state: str = "none") -> None:
        """统计结果行：文案 + 状态色（QSS QLabel[state=...]，替代散落 setStyleSheet）。"""
        self.lbl_result.setText(text)
        self.lbl_result.setProperty("state", state)
        repolish(self.lbl_result)

    def _update_header(self) -> None:
        if self._source == "saved" and self._old_ref:
            self.lbl_source.setText(f"编辑已有元素：[{self._old_ref[0]}] {self._old_ref[1]}")
            self.setWindowTitle(f"元素编辑 — {self._old_ref[1]}")
        else:
            self.lbl_source.setText("新捕获")
            self.setWindowTitle("元素编辑 — 新捕获")
        self.lbl_source.setProperty("mode", "saved" if self._source == "saved" else "new")
        repolish(self.lbl_source)
        self.lbl_source.setToolTip((self.info or {}).get("target_page") or "")

    @staticmethod
    def _safe_target_index(info: dict, default: int) -> int:
        """target_index 缺失/非数字时回退默认值（脏数据不让槽函数崩溃）。"""
        try:
            return int(info.get("target_index", default))
        except (TypeError, ValueError):
            return default

    def _fill(self, info: dict, keep_name: bool = False) -> None:
        # 1) 重建数据源
        self._loading = True
        try:
            layers = info.get("layers") or []
            self.layer_rules = {}
            for i, layer in enumerate(layers):
                try:
                    idx = int(layer.get("index", i))
                except (TypeError, ValueError):
                    idx = i
                rules = {}
                for rule in layer.get("rules") or []:
                    name = str(rule.get("name"))
                    if "on" in rule:
                        # 来自元素库：直接恢复保存时的启用状态
                        on = bool(rule.get("on"))
                    else:
                        # 新捕获：推荐项默认勾选；index 是纯结构兜底，不做默认
                        on = bool(rule.get("recommended")) and name != "index"
                    rules[name] = [rule.get("type", "等于"), str(rule.get("value", "")), on]
                self.layer_rules[idx] = rules

            saved_checked = info.get("checked_nodes")
            if saved_checked is not None:
                # 只接受数值型层号（历史库文件可能混入脏数据）
                self.layer_checked = {int(x) for x in saved_checked
                                      if isinstance(x, (int, float)) and x >= 0}
            else:
                # 默认只勾两层：目标层（链路最底层）+ 紧邻的上一级
                target = self._safe_target_index(info, len(layers) - 1)
                self.layer_checked = {target}
                if target - 1 >= 0:
                    self.layer_checked.add(target - 1)
            target = self._safe_target_index(info, len(layers) - 1)

            # 2) 层级树
            self.tree_layers.clear()
            for i, node in enumerate(info.get("node_path") or []):
                label = f"{i} <{node.get('tag')}>"
                attrs = node.get("attributes") or {}
                if attrs.get("id"):
                    label += f"#{attrs['id']}"
                cls_head = str(attrs.get("class") or "").split()
                if cls_head:
                    label += f".{cls_head[0]}"
                item = QTreeWidgetItem([label, str(node.get("index")),
                                        str(node.get("sibling_count")),
                                        str(node.get("innerText", ""))[:40]])
                item.setData(0, Qt.UserRole, i)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(0, Qt.Checked if i in self.layer_checked else Qt.Unchecked)
                item.setToolTip(0, f"层 {i}  <{node.get('tag')}>")
                layer_text = layers[i].get("text", "") if i < len(layers) else ""
                item.setToolTip(3, str(node.get("innerText", "")) or layer_text)
                if i == target:
                    font = QFont()
                    font.setBold(True)
                    item.setFont(0, font)
                    for c in range(4):
                        item.setForeground(c, QColor(200, 0, 0))
                self.tree_layers.addTopLevelItem(item)

            # 3) 展示目标层
            self._show_layer(target, select_row=target)

            self.lst_hits.clear()
            self._last_samples = []
            self._set_result("未统计")
            self.ed_action_result.clear()
            if not keep_name:
                self.ed_name.setText(self._auto_name(info))
        finally:
            self._loading = False

    def _show_layer(self, idx: int, select_row: int | None = None) -> None:
        """在右栏展示指定层级的可勾选标签。"""
        rules = self.layer_rules.get(idx) or {}
        self.cur_layer = idx
        self._loading = True
        try:
            self.tree_rules.clear()
            for name, spec in rules.items():
                mtype, value, enabled = spec[0], spec[1], spec[2]
                item = QTreeWidgetItem([name, mtype, value])
                item.setData(0, Qt.UserRole, name)
                item.setToolTip(1, "双击切换 等于 / 包含 / 正则")
                item.setToolTip(2, value)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEditable)
                item.setCheckState(0, Qt.Checked if enabled else Qt.Unchecked)
                if name == "index":
                    item.setForeground(0, QColor(150, 150, 150))     # index 仅兜底，灰显
                self.tree_rules.addTopLevelItem(item)
        finally:
            self._loading = False
        self._refresh_layer_label()

        if select_row is not None and 0 <= select_row < self.tree_layers.topLevelItemCount():
            self._loading = True
            try:
                self.tree_layers.setCurrentItem(self.tree_layers.topLevelItem(select_row))
            finally:
                self._loading = False

    def _refresh_layer_label(self) -> None:
        """右栏标题：显示当前层是谁、以及它有没有参与定位。"""
        idx = self.cur_layer
        if idx is None:
            self.lbl_layer.setText("点击左侧任一层级，这里显示它可用的标签")
            return
        tag = ""
        for layer in (self.info or {}).get("layers") or []:
            try:
                lidx = int(layer.get("index", -1))
            except (TypeError, ValueError):
                continue
            if lidx == idx:
                tag = f"<{layer.get('tag')}>"
                break
        in_use = "✓ 已参与定位" if idx in self.layer_checked else "✗ 未参与定位（左侧未勾选）"
        self.lbl_layer.setText(f"层 {idx} {tag} 的可勾选标签 — {in_use}")

    @staticmethod
    def _auto_name(info: dict) -> str:
        tag = info.get("tag_name") or "ele"
        prefix = {"button": "btn", "input": "input", "textarea": "input", "select": "select",
                  "a": "link", "table": "table", "img": "img"}.get(tag, "ele")
        for layer in reversed(info.get("layers") or []):
            for rule in layer.get("rules") or []:
                if rule.get("recommended") and rule.get("name") != "index":
                    txt = str(rule.get("value", ""))
                    txt = "".join(ch if (ch.isalnum() or ch in "_-" or "\u4e00" <= ch <= "\u9fff") else "_"
                                  for ch in txt).strip("_")[:24]
                    if txt:
                        return f"{prefix}_{txt}"
        return f"{prefix}_{tag}"

    # ---------------- 勾选联动 ----------------
    def on_layer_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        """层级勾选变化 → checked_nodes。"""
        if self._loading or column != 0:
            return
        idx = item.data(0, Qt.UserRole)
        if idx is None:
            return
        if item.checkState(0) == Qt.Checked:
            self.layer_checked.add(int(idx))
        else:
            self.layer_checked.discard(int(idx))
        if self.cur_layer is not None:
            self._refresh_layer_label()

    def on_layer_current_changed(self, current: QTreeWidgetItem, _previous) -> None:
        """点击层级 → 右栏切换成该层的标签。"""
        if self._loading or current is None:
            return
        idx = current.data(0, Qt.UserRole)
        if idx is None:
            return
        self._show_layer(int(idx))

    def on_rule_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        """标签的勾选/编辑变化 → 直接写回 layer_rules（切层也不会丢）。"""
        if self._loading or self.cur_layer is None:
            return
        name = item.data(0, Qt.UserRole)
        if name is None:
            return
        spec = self.layer_rules.get(self.cur_layer, {}).get(str(name))
        if spec is None:
            return
        if column == 0:
            spec[2] = item.checkState(0) == Qt.Checked
        elif column == 1:
            spec[0] = item.text(1)
        elif column == 2:
            spec[1] = item.text(2)

    def on_rule_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if self._loading or column != 1:
            return
        cur = item.text(1)
        nxt = MATCH_TYPES[(MATCH_TYPES.index(cur) + 1) % len(MATCH_TYPES)] \
            if cur in MATCH_TYPES else MATCH_TYPES[0]
        item.setText(1, nxt)

    def on_uncheck_all(self) -> None:
        self._loading = True
        try:
            for i in range(self.tree_layers.topLevelItemCount()):
                self.tree_layers.topLevelItem(i).setCheckState(0, Qt.Unchecked)
        finally:
            self._loading = False
        self.layer_checked.clear()
        if self.cur_layer is not None:
            self._show_layer(self.cur_layer)

    def on_restore_recommend(self) -> None:
        if not self.info:
            return
        if self._source == "saved":
            QMessageBox.information(
                self, "无法恢复推荐",
                "该元素来自元素库，只保存了勾选结果、没有采集时的推荐信息。\n"
                "可手动勾选/取消标签进行调整。")
            return
        self._fill(self.info, keep_name=True)

    # ---------------- 构造 payload ----------------
    def build_payload(self) -> dict | None:
        if not self.info:
            return None
        total = len(self.info.get("node_path") or [])
        checked, node_rules = [], {}
        for idx in sorted(self.layer_checked):
            if not (0 <= idx < total):
                continue
            # 勾选即参与定位：即使该层一个标签都没启用，也会按 tag 收窄
            checked.append(idx)
            node_rules[str(idx)] = {k: list(v)
                                    for k, v in (self.layer_rules.get(idx) or {}).items()}
        if not checked:
            return None
        return {
            "node_path": self.info.get("node_path") or [],
            "checked": checked,
            "node_rules": node_rules,
        }

    # ---------------- 统计 + 高亮核对 ----------------
    def on_count(self) -> None:
        payload = self.build_payload()
        if not payload:
            QMessageBox.information(self, "没有勾选层级", "请在左侧至少勾选一个层级。")
            return
        if not self.main._busy("正在统计匹配数量 ..."):
            return
        try:
            result = self.main.cdp.count_matches(payload)
        except (CdpClosed, CdpError, CdpTimeout) as exc:
            self._set_result(str(exc), "err")
            return
        except Exception as exc:  # noqa: BLE001  槽内兜底：未分类异常不逃逸
            self._set_result(f"统计异常：{exc}", "err")
            return
        finally:
            self.main._unbusy()

        if not isinstance(result, dict):
            self._set_result("统计失败（脚本未返回结果）", "err")
            return
        if not result.get("ok"):
            self._set_result(f"统计失败：{result.get('error')}", "err")
            return

        try:
            count = int(result.get("count", 0))
        except (TypeError, ValueError):
            count = 0
        state = "ok" if count == 1 else ("err" if count == 0 else "warn")
        self._set_result(
            f"匹配到 {count} 个元素" + ("（唯一 ✓）" if count == 1 else ""), state)

        # 逐层收窄过程 + 匹配样本
        self.lst_hits.clear()
        for step in result.get("trace") or []:
            self.lst_hits.addItem(f"[收窄] 层 {step.get('layer')} <{step.get('tag')}> → 剩 {step.get('count')} 个")
        samples = result.get("samples") or []
        self._last_samples = samples
        for s in samples:
            self.lst_hits.addItem(
                f"<{s.get('tag')}>  ({int(s.get('x', 0))},{int(s.get('y', 0))})  {s.get('text', '')}")

        # 统计完直接在页面上标记全部匹配（带序号）——核对"是不是目标元素"就看这个
        if count > 0:
            self._paint_marks(quiet=True)
        else:
            self._clear_marks()

    def on_hit_selected(self, row: int) -> None:
        """点击样本列表时把对应标记滚到视口中间并强调（"[收窄]"行跳过）。"""
        if not self._last_samples:
            return
        trace_len = 0
        for i in range(self.lst_hits.count()):
            if self.lst_hits.item(i).text().startswith("[收窄]"):
                trace_len += 1
        idx = row - trace_len
        if 0 <= idx < len(self._last_samples):
            self.main.cdp.focus_mark(idx)      # 没有标记时该调用无副作用

    def on_flash_all(self) -> None:
        """标记 / 清除：在页面上同时标出全部匹配位置（左上角数字是序号）。"""
        if self._marks_on:
            self._clear_marks()
            self.ed_action_result.setText("已清除页面上的匹配标记")
            return
        self._paint_marks()

    def _paint_marks(self, quiet: bool = False) -> None:
        """在页面里给全部匹配元素画标记框 + 左上角序号（滚动/缩放时跟随）。"""
        payload = self.build_payload()
        if not payload:
            if not quiet:
                QMessageBox.information(self, "没有勾选层级", "请在左侧至少勾选一个层级。")
            return
        if not self.main._busy("正在标记匹配位置 ..."):
            return
        try:
            result = self.main.cdp.paint_marks(payload)
        except (CdpClosed, CdpError, CdpTimeout) as exc:
            self.ed_action_result.setText(str(exc))
            return
        except Exception as exc:  # noqa: BLE001  槽内兜底：未分类异常不逃逸
            self.ed_action_result.setText(f"标记异常：{exc}")
            return
        finally:
            self.main._unbusy()
        if not isinstance(result, dict) or not result.get("ok"):
            err = (result or {}).get("error") or "脚本未返回结果"
            if not quiet:
                self.ed_action_result.setText(f"标记失败：{err}")
            return
        count = int(result.get("count", 0))
        marked = int(result.get("marked", 0))
        self._marks_on = marked > 0
        self.btn_flash.setText("清除标记" if self._marks_on else "标记全部匹配")
        if marked <= 0:
            if not quiet:
                self.ed_action_result.setText("没有匹配到元素，无可标记位置")
            return
        extra = f"（共 {count} 个，只标记前 {marked} 个）" if count > marked else ""
        if not quiet:
            self.ed_action_result.setText(
                f"已标记 {marked} 个匹配位置，左上角数字是序号{extra}；页面滚动会自动跟随")

    def _clear_marks(self) -> None:
        self.main.cdp.clear_marks()
        self._marks_on = False
        self.btn_flash.setText("标记全部匹配")

    # ---------------- 验证操作（点击 / 读取文本 / 写入文本） ----------------
    def _run_action(self, action: str, text: str = "") -> dict | None:
        """执行一个基于当前规则的定位动作。失败时结果写进 ed_action_result。"""
        payload = self.build_payload()
        if not payload:
            QMessageBox.information(self, "没有勾选层级", "请在左侧至少勾选一个层级。")
            return None
        tip = {"click": "正在点击元素 ...", "text": "正在读取文本 ...",
               "input": "正在写入文本 ..."}.get(action, "执行中 ...")
        if not self.main._busy(tip):
            return None
        try:
            result = self.main.cdp.run_action(payload, action, text)
        except (CdpClosed, CdpError, CdpTimeout) as exc:
            self.ed_action_result.setText(str(exc))
            return None
        except Exception as exc:  # noqa: BLE001  槽内兜底：未分类异常不逃逸
            self.ed_action_result.setText(f"操作异常：{exc}")
            return None
        finally:
            self.main._unbusy()
        if not isinstance(result, dict) or not result.get("ok"):
            err = (result or {}).get("error") or "脚本未返回结果"
            self.ed_action_result.setText(f"操作失败：{err}")
            return None
        if action in ("click", "text", "input") and not result.get("found"):
            self.ed_action_result.setText("操作失败：当前规则没有匹配到任何元素")
            return None
        return result

    def on_click_element(self) -> None:
        res = self._run_action("click")
        if not res:
            return
        self.ed_action_result.setText(
            f"已点击 <{res.get('tag')}>：{str(res.get('text', ''))[:120]}")
        self.main.cdp.focus_mark(0)            # 把操作目标（第 1 个匹配）滚到视口并强调

    def on_read_text(self) -> None:
        res = self._run_action("text")
        if not res:
            return
        text = str(res.get("text", ""))
        self.ed_action_result.setText(text[:2000] + ("..." if len(text) > 2000 else ""))
        self.main.cdp.focus_mark(0)

    def on_write_text(self) -> None:
        text = self.ed_input.text()
        res = self._run_action("input", text)
        if not res:
            return
        self.ed_action_result.setText(
            f"已写入 {len(text)} 字符；元素当前值：{str(res.get('value', ''))[:200]}")
        self.main.cdp.focus_mark(0)

    # ---------------- 保存 ----------------
    def on_save(self) -> None:
        if not self.info:
            return
        if not self.main._lib_path:
            QMessageBox.information(
                self, "未打开元素库",
                "请先在主窗口点“打开元素库 ...”选择要维护的 json 文件。")
            return
        name = self.ed_name.text().strip()
        if not name:
            QMessageBox.warning(self, "缺少元素名", "请填写元素名")
            return
        group = self.cb_group.currentText().strip() or "main_page"
        payload = self.build_payload()
        if not payload:
            QMessageBox.information(self, "没有勾选层级", "请在左侧至少勾选一个层级。")
            return

        item = {
            "id": self._base_id or uuid.uuid4().hex[:8],
            "name": name,
            "target_page": self.info.get("target_page")
            or ((self.main.cdp.current or {}).get("url", "")),
            "tag_name": self.info.get("tag_name", ""),
            "outer_html": self.info.get("outer_html", ""),
            "screenshot_b64": "",
            "timestamp": self.info.get("timestamp") or time.time(),
            "group_name": group,
            "xpath": self.info.get("xpath", ""),
            "verify_mode": "default",
            "target_type": "page",
            "node_path": self.info.get("node_path") or [],
            "attributes": self.info.get("attributes") or {},
            "checked_nodes": payload["checked"],
            "node_match_rules": payload["node_rules"],
        }
        try:
            items = self.main.upsert_item(item, old=self._old_ref)
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))
            return
        self._old_ref = (group, name)          # 之后的再次保存基于新身份
        self._base_id = item["id"]
        self._source = "saved"
        self._update_header()
        self.main.statusBar().showMessage(
            f"已保存 [{group}] {name}（现共 {len(items)} 条）")
        # 保存成功即关闭编辑窗：走 close() 统一触发 closeEvent（清除页面标记 +
        # 注销 main._editor）。不能用 accept()——WA_DeleteOnClose 下 accept→done
        # 会销毁 C++ 对象但不经过 closeEvent，留下悬垂引用与残留校验标记。
        self.close()

    # ---------------- 关闭 ----------------
    def closeEvent(self, event) -> None:
        self.main.cdp.clear_marks()            # 顺手清掉页面上的标记，别留在网页里
        if self.main._editor is self:
            self.main._editor = None
        super().closeEvent(event)


# --------------------------------------------------------------------------- #
# 主窗口
# --------------------------------------------------------------------------- #

