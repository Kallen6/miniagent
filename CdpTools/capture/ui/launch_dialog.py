"""Chrome 启动参数对话框（路径/profile/端口/额外参数，配置持久化）。"""
from __future__ import annotations

import subprocess

from PyQt5.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget,
)
from PyQt5.QtGui import QFont

from ..config import default_profile_dir, find_browser, load_launch_config, save_launch_config


class ChromeLaunchDialog(QDialog):
    """以远程调试模式启动 Chromium 系浏览器的参数对话框。"""

    def __init__(self, parent=None, port: int = 9223):
        super().__init__(parent)
        self.setWindowTitle("启动浏览器（远程调试模式）")
        self.setMinimumWidth(680)

        form = QFormLayout(self)
        saved = load_launch_config()

        row = QHBoxLayout()
        self.ed_path = QLineEdit(saved.get("browser_path") or find_browser())
        self.ed_path.setPlaceholderText("chrome.exe / msedge.exe 的完整路径")
        row.addWidget(self.ed_path, 1)
        btn = QPushButton("浏览")
        btn.clicked.connect(self._pick_path)
        row.addWidget(btn)
        form.addRow("浏览器路径", self._wrap(row))

        row2 = QHBoxLayout()
        self.ed_profile = QLineEdit(saved.get("profile_dir") or default_profile_dir(port))
        row2.addWidget(self.ed_profile, 1)
        btn2 = QPushButton("浏览")
        btn2.clicked.connect(self._pick_profile)
        row2.addWidget(btn2)
        form.addRow("用户数据目录", self._wrap(row2))

        self.ed_port = QLineEdit(str(saved.get("port") or port))
        form.addRow("调试端口", self.ed_port)

        self.ed_args = QLineEdit(saved.get("extra_args", ""))
        self.ed_args.setPlaceholderText("可选，例如 --window-size=1500,900")
        form.addRow("附加参数", self.ed_args)

        self.lbl_cmd = QLineEdit()
        self.lbl_cmd.setReadOnly(True)
        font = QFont("Consolas")
        font.setPointSize(8)
        self.lbl_cmd.setFont(font)
        form.addRow("将执行命令", self.lbl_cmd)

        hint = QLabel(
            "说明：\n"
            "  · 用户数据目录最关键。换成全新目录 = 开一个干净浏览器：登录态、代理/证书配置、\n"
            "    已装扩展全都没有，可能出现打不开网页的情况。建议沿用你平时调试用的那个目录。\n"
            "  · 该目录若已被另一个浏览器实例占用，新进程会把参数转交给已有实例然后自己退出，\n"
            "    调试端口不会打开——这种情况请先完全退出 Chrome。\n"
            "  · --remote-allow-origins=* 会自动带上，缺了它 WebSocket 握手会返回 403。")
        hint.setWordWrap(True)
        form.addRow(hint)

        for widget in (self.ed_path, self.ed_profile, self.ed_port, self.ed_args):
            widget.textChanged.connect(self._update_preview)
        self._update_preview()

        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("启动")
        box.button(QDialogButtonBox.Cancel).setText("取消")
        box.accepted.connect(self._on_ok)
        box.rejected.connect(self.reject)
        form.addRow(box)

    def _update_preview(self) -> None:
        """实时显示将要执行的命令行，方便和自己惯用的 bat 对照。"""
        self.lbl_cmd.setText(subprocess.list2cmdline(self.build_command()))
        self.lbl_cmd.setCursorPosition(0)

    def _on_ok(self) -> None:
        save_launch_config({
            "browser_path": self.ed_path.text().strip(),
            "profile_dir": self.ed_profile.text().strip(),
            "port": self.ed_port.text().strip(),
            "extra_args": self.ed_args.text().strip(),
        })
        self.accept()

    @staticmethod
    def _wrap(layout) -> QWidget:
        holder = QWidget()
        holder.setLayout(layout)
        layout.setContentsMargins(0, 0, 0, 0)
        return holder

    def _pick_path(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择浏览器可执行文件", "",
                                              "可执行文件 (*.exe)")
        if path:
            self.ed_path.setText(path)

    def _pick_profile(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择用户数据目录",
                                                self.ed_profile.text())
        if path:
            self.ed_profile.setText(path)

    def build_command(self) -> list:
        args = [
            self.ed_path.text().strip(),
            f"--remote-debugging-port={self.ed_port.text().strip()}",
            "--remote-allow-origins=*",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        profile = self.ed_profile.text().strip()
        if profile:
            args.append(f"--user-data-dir={profile}")
        args.extend(self.ed_args.text().split())
        return args


# --------------------------------------------------------------------------- #
# 元素库查看器（按分组展示已有元素）
# --------------------------------------------------------------------------- #

