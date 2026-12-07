"""捕获器视觉主题：调色板 token + 全局 QSS 一处定义。

设计基调延续 DevTools 风格标记色：主色 #1565c0（原标记聚焦蓝）、
强调 #ff5722（原标记橙）。控件只标注 objectName / 动态 property，
外观统一在 build_qss() 里定义——改观感不动逻辑，样式单一定义点。
"""
from __future__ import annotations

PALETTE = {
    "primary": "#1565c0",
    "primary_hover": "#0d4a94",
    "primary_pressed": "#093c7c",
    "accent": "#ff5722",
    "accent_hover": "#e64a19",
    "success": "#2e7d32",
    "warn": "#b26a00",
    "danger": "#c62828",
    "text": "#1f2933",
    "text_muted": "#666666",
    "line": "#e0e0e0",
    "panel": "#f5f6f7",
    "row_alt": "#f7f8fa",
}


def repolish(widget) -> None:
    """动态 property 变化后刷新样式（QSS 属性选择器需要重新 polish 才生效）。"""
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def build_qss() -> str:
    p = PALETTE
    return f"""
/* ---------- 全局 ---------- */
QWidget {{ font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif; font-size: 9pt; color: {p['text']}; }}
QMainWindow, QDialog {{ background: #ffffff; }}
QToolTip {{ background: #37474f; color: #ffffff; border: none; padding: 4px 6px; }}

/* ---------- 输入控件 ---------- */
QLineEdit, QComboBox, QListWidget, QTreeWidget {{
    border: 1px solid {p['line']}; border-radius: 3px;
    background: #ffffff; padding: 2px 4px;
}}
QLineEdit:focus, QComboBox:focus {{ border: 1px solid {p['primary']}; }}
QLineEdit[readOnly="true"] {{ background: {p['panel']}; }}
QLineEdit#mono {{ font-family: Consolas, monospace; font-size: 8pt; }}
QComboBox QAbstractItemView {{ selection-background-color: {p['primary']}; }}

/* ---------- 树 / 列表 ---------- */
QTreeWidget {{ alternate-background-color: {p['row_alt']}; }}
QListWidget {{ alternate-background-color: {p['row_alt']}; }}
QTreeWidget::item:hover, QListWidget::item:hover {{ background: #eef3fa; }}
QTreeWidget::item:selected, QListWidget::item:selected {{
    background: {p['primary']}; color: #ffffff;
}}
QHeaderView::section {{
    background: {p['panel']}; border: none; border-bottom: 1px solid {p['line']};
    padding: 3px 6px; font-weight: bold;
}}

/* ---------- 按钮（默认 = 次级；主/危险/激活用 objectName 与 property 分级） ---------- */
QPushButton {{
    background: #ffffff; border: 1px solid #c9ccd1; border-radius: 3px;
    padding: 4px 12px;
}}
QPushButton:hover {{ border-color: {p['primary']}; color: {p['primary']}; }}
QPushButton:pressed {{ background: #eef3fa; }}
QPushButton:disabled {{ color: #9aa0a6; background: {p['panel']}; border-color: {p['line']}; }}
QPushButton#btn_primary {{
    background: {p['primary']}; color: #ffffff; border: 1px solid {p['primary']};
    font-weight: bold;
}}
QPushButton#btn_primary:hover {{ background: {p['primary_hover']}; }}
QPushButton#btn_primary:pressed {{ background: {p['primary_pressed']}; }}
QPushButton#btn_primary:disabled {{ background: #a9c4e3; border-color: #a9c4e3; color: #f0f4fa; }}
QPushButton#btn_danger {{ color: {p['danger']}; border-color: #e6b3ae; }}
QPushButton#btn_danger:hover {{ background: {p['danger']}; color: #ffffff; border-color: {p['danger']}; }}
QPushButton[active="true"] {{
    background: {p['accent']}; color: #ffffff; border: 1px solid {p['accent']};
    font-weight: bold;
}}
QPushButton[active="true"]:hover {{ background: {p['accent_hover']}; }}

/* ---------- 标签 ---------- */
QLabel#lbl_hint {{ color: {p['text_muted']}; }}
QLabel#lbl_source {{ color: #546e7a; background: {p['panel']}; border-radius: 9px; padding: 1px 10px; }}
QLabel#lbl_source[mode="new"] {{ color: {p['primary']}; background: #e3f0fb; }}
QLabel[state="ok"] {{ color: {p['success']}; font-weight: bold; }}
QLabel[state="err"] {{ color: {p['danger']}; font-weight: bold; }}
QLabel[state="warn"] {{ color: {p['warn']}; font-weight: bold; }}
QLabel[state="none"] {{ color: {p['text']}; font-weight: bold; }}

/* ---------- 容器 / 布局 ---------- */
QGroupBox {{
    border: 1px solid {p['line']}; border-radius: 4px; margin-top: 8px;
    background: #ffffff;
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: {p['text_muted']}; }}
QSplitter::handle {{ background: {p['line']}; }}
QSplitter::handle:horizontal {{ width: 2px; }}
QSplitter::handle:vertical {{ height: 2px; }}
QStatusBar {{ background: {p['panel']}; }}
QStatusBar::item {{ border: none; }}
"""
