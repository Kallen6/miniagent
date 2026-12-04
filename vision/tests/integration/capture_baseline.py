"""P1.7 基准截图生成（显式运行，不进入默认测试发现）。

用法（项目根目录）:
    miniagt/Scripts/python.exe vision/tests/integration/capture_baseline.py

复用 CdpTools Browser 启动 headless Chrome/Edge 打开 basic_controls.html，
通过 Emulation.setDeviceMetricsOverride 生成 4 个变体截图存入
vision/artifacts/baseline/（不入库）：

  baseline-1280x720-dpr1.png    1280x720, DPR=1    （真值坐标系）
  baseline-1280x720-dpr1.5.png  1280x720, DPR=1.5  （1920x1080 像素图）
  baseline-1280x720-dpr2.png    1280x720, DPR=2    （2560x1440 像素图）
  baseline-800x600-dpr1.png     800x600,  DPR=1    （小视口裁切场景）
"""
from __future__ import annotations

import base64
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "CdpTools"))

from cdp_flow import Browser  # noqa: E402

PAGE = ROOT / "vision" / "tests" / "pages" / "basic_controls.html"
OUT_DIR = ROOT / "vision" / "artifacts" / "baseline"
PORT = 9333

VARIANTS = [
    ("baseline-1280x720-dpr1.png", 1280, 720, 1.0),
    ("baseline-1280x720-dpr1.5.png", 1280, 720, 1.5),
    ("baseline-1280x720-dpr2.png", 1280, 720, 2.0),
    ("baseline-800x600-dpr1.png", 800, 600, 1.0),
]


def main() -> int:
    if not PAGE.is_file():
        print(f"测试页不存在: {PAGE}")
        return 2
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    browser = Browser.launch(
        port=PORT, url=PAGE.resolve().as_uri(), headless=True,
        window_size=(1280, 720),
    )
    try:
        tab = browser.current
        if tab is None:
            tab = browser.new_tab(PAGE.resolve().as_uri())
        # 不传 url_hint：CdpTools 的 _url_matches 只做前缀匹配，子串提示对 file:// URL 永远不命中
        tab.wait_ready(timeout=20)
        session = tab.session  # property，不是方法
        session.call("Page.enable")
        for name, width, height, dpr in VARIANTS:
            session.call(
                "Emulation.setDeviceMetricsOverride",
                width=width, height=height,
                deviceScaleFactor=dpr, mobile=False,
            )
            time.sleep(0.3)  # 等待重排
            result = session.call(
                "Page.captureScreenshot",
                format="png",
                captureBeyondViewport=False,
                optimizeForSpeed=True,
            )
            data = base64.b64decode(result["data"])
            out = OUT_DIR / name
            out.write_bytes(data)
            print(f"{name}: {len(data)} bytes")
        print(f"完成，共 {len(VARIANTS)} 张，目录: {OUT_DIR}")
        return 0
    finally:
        browser.close(kill=True)


if __name__ == "__main__":
    sys.exit(main())
