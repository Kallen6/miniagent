"""元素库总览对话框与元素信息摘要函数。"""
from __future__ import annotations

import json
import os

from PyQt5.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)
from PyQt5.QtGui import QFont


class LibraryViewerDialog(QDialog):
    """非模态查看窗口：按分组列出当前元素库里的已有元素，便于维护时对照。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path = ""
        self.resize(900, 540)
        self.setWindowTitle("元素库")

        v = QVBoxLayout(self)
        self.lbl_file = QLabel("—")
        bold = QFont()
        bold.setBold(True)
        self.lbl_file.setFont(bold)
        self.lbl_file.setWordWrap(True)
        v.addWidget(self.lbl_file)

        self.tree = QTreeWidget()
        self.tree.setAlternatingRowColors(True)
        self.tree.setHeaderLabels(["分组 / 元素", "标签", "xpath", "页面"])
        self.tree.setColumnWidth(0, 240)
        self.tree.setColumnWidth(1, 60)
        self.tree.setColumnWidth(2, 320)
        self.tree.setColumnWidth(3, 220)
        v.addWidget(self.tree, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        btn_reload = QPushButton("刷新")
        btn_reload.setToolTip("重新从磁盘读取（文件可能被本工具之外的操作改过）")
        btn_reload.clicked.connect(self.reload_from_disk)
        row.addWidget(btn_reload)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.close)
        row.addWidget(btn_close)
        v.addLayout(row)

    def load(self, path: str, items: list) -> None:
        """填充数据：分组为父节点（带数量），元素为子节点。"""
        self.path = path
        groups: dict = {}
        for e in items:
            groups.setdefault(str(e.get("group_name") or "main_page"), []).append(e)

        self.tree.clear()
        for gname in sorted(groups):
            els = groups[gname]
            top = QTreeWidgetItem([f"{gname}（{len(els)} 个）", "", "", ""])
            bold = top.font(0)
            bold.setBold(True)
            top.setFont(0, bold)
            top.setToolTip(0, f"分组 {gname}：{len(els)} 个元素")
            self.tree.addTopLevelItem(top)
            for e in els:
                name = str(e.get("name") or "")
                xpath = str(e.get("xpath") or "")
                page = str(e.get("target_page") or "")
                child = QTreeWidgetItem([name, str(e.get("tag_name") or ""), xpath, page])
                child.setToolTip(0, name)
                child.setToolTip(2, xpath)
                child.setToolTip(3, page)
                top.addChild(child)
            top.setExpanded(True)

        self.lbl_file.setText(f"{path} —— 共 {len(items)} 条元素 / {len(groups)} 个分组")
        self.setWindowTitle(f"元素库 — {os.path.basename(path)}")

    def reload_from_disk(self) -> None:
        if not self.path:
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as exc:
            QMessageBox.critical(self, "读取失败", str(exc))
            return
        if not isinstance(data, list):
            QMessageBox.critical(self, "读取失败", "元素库顶层不是数组")
            return
        self.load(self.path, data)


# --------------------------------------------------------------------------- #
# 元素编辑窗口（拾取后自动打开；双击库中元素也可打开）
# --------------------------------------------------------------------------- #
def info_from_item(item: dict) -> dict:
    """把元素库里的一条记录还原成编辑器需要的 info（node_path + 每层候选规则 + 已存勾选）。

    · 候选规则来自 node_path 的 attributes（默认 等于 方式），再被 node_match_rules 覆盖；
    · 规则带 "on" 字段 → _fill 直接按它恢复启用状态（区别于新捕获时的 recommended 逻辑）。
    """
    node_path = item.get("node_path") or []
    saved_rules = item.get("node_match_rules") or {}
    layers = []
    for i, node in enumerate(node_path):
        rules = []
        by_name = {}
        for k, v in (node.get("attributes") or {}).items():
            rule = {"name": k, "type": "等于", "value": str(v), "on": False}
            rules.append(rule)
            by_name[k] = rule
        for k, spec in (saved_rules.get(str(i)) or {}).items():
            if not isinstance(spec, (list, tuple)) or len(spec) < 3:
                continue
            rule = by_name.get(k)
            if rule is None:
                rule = {"name": k, "type": spec[0], "value": spec[1], "on": False}
                rules.append(rule)
                by_name[k] = rule
            rule["type"], rule["value"], rule["on"] = spec[0], spec[1], bool(spec[2])
        if "index" not in by_name:
            rules.append({"name": "index", "type": "等于",
                          "value": str(node.get("index", 0)), "on": False})
        layers.append({"index": i, "tag": node.get("tag", ""),
                       "text": str(node.get("innerText", ""))[:40], "rules": rules})
    checked = [int(x) for x in (item.get("checked_nodes") or [])
               if isinstance(x, (int, float))]
    return {
        "tag_name": item.get("tag_name", ""),
        "xpath": item.get("xpath", ""),
        "attributes": item.get("attributes") or {},
        "outer_html": item.get("outer_html", ""),
        "node_path": node_path,
        "layers": layers,
        "target_index": max(checked) if checked else max(0, len(node_path) - 1),
        "checked_nodes": checked,
        "target_page": item.get("target_page", ""),
        "timestamp": item.get("timestamp") or 0,
    }



