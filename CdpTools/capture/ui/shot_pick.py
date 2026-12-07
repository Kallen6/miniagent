"""截图拾取对话框：视口截图 + 图上点选捕获（不依赖页面可见性）。"""
from __future__ import annotations

from PyQt5.QtCore import QEventLoop, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QImage, QPixmap
from PyQt5.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QVBoxLayout,
)

from ..cdp_client import CdpClient, CdpClosed, CdpError, CdpTimeout
from ..constants import SHOT_SCROLL_STEP


class _ShotLabel(QLabel):
    """截图控件：把显示坐标换算回截图原始像素坐标发出去。"""

    clicked = pyqtSignal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scale = 1.0                       # 图像素 -> 屏幕像素
        self.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.setCursor(Qt.CrossCursor)

    def set_scale(self, scale: float) -> None:
        self._scale = max(0.01, float(scale))

    def _to_image(self, pos):
        s = self._scale or 1.0
        return pos.x() / s, pos.y() / s

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.pixmap() is not None:
            x, y = self._to_image(event.pos())
            self.clicked.emit(x, y)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        x, y = self._to_image(event.pos())
        self.setToolTip(f"截图坐标 ({x:.0f}, {y:.0f})")
        super().mouseMoveEvent(event)


class ShotPickDialog(QDialog):
    """截图拾取：Chrome 窗口在屏幕外、被挡住或标签页在后台时用它取元素。

    原生拾取（Overlay.setInspectMode + 真实鼠标）在页面 hidden 时收不到任何输入，
    而且 CDP 合成的鼠标事件本来就会被 inspect 命中忽略；这里改走
    "截图 → 在图上点选 → DOM.getNodeForLocation 按坐标命中"，两个接口都不要求
    窗口可见，也不要求页面有焦点。

    操作：刷新截图 → 在图上单击目标元素（目标不在截图里时先"向下滚动"再刷新）
    → 弹出的编辑窗口里继续勾选规则。
    """

    picked = pyqtSignal(dict)

    def __init__(self, parent=None, cdp: CdpClient | None = None):
        super().__init__(parent)
        self.setWindowTitle("截图拾取 — 窗口隐藏/屏幕外也能用")
        self.setMinimumSize(780, 560)
        self.cdp = cdp
        self._image: QImage | None = None
        self._css_w = 1.0
        self._css_h = 1.0
        self._dpr = 1.0

        v = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新截图")
        self.btn_refresh.setToolTip("重新截取当前视口（页面变化或滚动后点它）")
        self.btn_refresh.clicked.connect(self.refresh)
        bar.addWidget(self.btn_refresh)

        self.btn_up = QPushButton("向上滚动")
        self.btn_up.clicked.connect(lambda: self.scroll_page(-SHOT_SCROLL_STEP))
        bar.addWidget(self.btn_up)
        self.btn_down = QPushButton("向下滚动")
        self.btn_down.clicked.connect(lambda: self.scroll_page(SHOT_SCROLL_STEP))
        bar.addWidget(self.btn_down)

        self.btn_fit = QPushButton("适应窗口")
        self.btn_fit.setCheckable(True)
        self.btn_fit.setChecked(True)
        self.btn_fit.setToolTip("勾选=整幅缩放到窗口内；取消=按原始像素 1:1 显示（配滚动条看细节）")
        self.btn_fit.toggled.connect(lambda _=False: self._apply_scale())
        bar.addWidget(self.btn_fit)

        bar.addStretch(1)
        self.lb_state = QLabel("")
        bar.addWidget(self.lb_state)
        v.addLayout(bar)

        self.area = QScrollArea(self)
        self.area.setWidgetResizable(False)
        self.area.setAlignment(Qt.AlignCenter)
        self.label = _ShotLabel()
        self.label.clicked.connect(self.on_click)
        self.area.setWidget(self.label)
        v.addWidget(self.area, 1)

        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("在图上单击目标元素即可捕获。"), 1)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.close)
        bottom.addWidget(btn_close)
        v.addLayout(bottom)

    # ---------------- 截图 ----------------
    def refresh(self) -> None:
        if self.cdp is None or not self.cdp.alive():
            self.lb_state.setText("未连接页面")
            return
        self.lb_state.setText("正在截图 ...")
        QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
        try:
            shot = self.cdp.screenshot()
        except Exception as exc:
            self.lb_state.setText(f"截图失败：{exc}")
            return
        if not shot:
            self.lb_state.setText("截图失败（页面可能正在加载，稍后重试）")
            return
        raw, self._css_w, self._css_h, self._dpr = shot
        image = QImage.fromData(raw, "PNG")
        if image.isNull():
            self.lb_state.setText("截图解码失败")
            return
        self._image = image
        self._apply_scale()
        self.lb_state.setText(
            f"截图 {image.width()}×{image.height()}px / 视口 {self._css_w:.0f}×{self._css_h:.0f}")

    def scroll_page(self, delta: int) -> None:
        """滚动页面后重截：截图只有当前视口，页面下半部分得滚出来。"""
        if self.cdp is None or not self.cdp.alive():
            return
        try:
            self.cdp.evaluate(f"window.scrollBy(0, {int(delta)})")
        except Exception as exc:
            self.lb_state.setText(f"滚动失败：{exc}")
            return
        QTimer.singleShot(250, self.refresh)     # 等一帧渲染完再截，否则截到旧画面

    def _apply_scale(self) -> None:
        if self._image is None:
            return
        if self.btn_fit.isChecked():
            avail_w = max(160, self.area.viewport().width() - 4)
            avail_h = max(160, self.area.viewport().height() - 4)
            scale = min(avail_w / self._image.width(),
                        avail_h / self._image.height(), 1.0)
        else:
            scale = 1.0
        pix = QPixmap.fromImage(self._image)
        target = (max(1, int(round(pix.width() * scale))),
                  max(1, int(round(pix.height() * scale))))
        if target != (pix.width(), pix.height()):
            pix = pix.scaled(target[0], target[1], Qt.KeepAspectRatio,
                             Qt.SmoothTransformation)
        self.label.set_scale(pix.width() / self._image.width())
        self.label.setPixmap(pix)
        self.label.resize(pix.size())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.btn_fit.isChecked():
            self._apply_scale()

    # ---------------- 点选 ----------------
    def on_click(self, img_x: float, img_y: float) -> None:
        """截图坐标 → 页面 CSS 坐标 → 命中元素。"""
        if self.cdp is None or not self.cdp.alive() or self._image is None:
            return
        # 截图是设备像素：宽 = 视口 CSS × dpr（dpr ≠ 1 的高分屏会放大）；
        # 万一版式和 dpr 对不上（浏览器缩放等），退回等比例的线性映射。
        if abs(self._image.width() - self._css_w * self._dpr) > 2:
            css_x = img_x * self._css_w / max(1, self._image.width())
            css_y = img_y * self._css_h / max(1, self._image.height())
        else:
            css_x = img_x / self._dpr
            css_y = img_y / self._dpr
        css_x = min(max(css_x, 0.0), max(self._css_w - 1.0, 0.0))
        css_y = min(max(css_y, 0.0), max(self._css_h - 1.0, 0.0))

        self.lb_state.setText(f"正在命中 ({css_x:.0f}, {css_y:.0f}) ...")
        QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
        try:
            node = self.cdp.node_at(css_x, css_y)
        except CdpClosed as exc:
            self.lb_state.setText(str(exc))
            return
        except Exception as exc:
            self.lb_state.setText(f"命中失败：{exc}")
            return
        if not node:
            self.lb_state.setText("该位置没有元素（空白/滚动条），换一处再点")
            return
        try:
            info = self.cdp.capture(node)
        except CdpClosed as exc:
            self.lb_state.setText(str(exc))
            return
        except (CdpError, CdpTimeout) as exc:
            self.lb_state.setText(f"读取元素信息失败：{exc}")
            return
        if not info:
            self.lb_state.setText("读取元素信息失败，刷新截图后重试")
            return
        self.lb_state.setText(
            f"已捕获 <{info.get('tag_name')}> {(info.get('xpath') or '')[:60]}")
        self.picked.emit(info)



