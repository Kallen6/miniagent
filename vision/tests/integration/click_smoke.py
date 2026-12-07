"""P4.7 视觉点击集成冒烟（显式运行，文件名不含 test_ 前缀，不进入默认测试发现）。

用法（项目根目录）:
    miniagt/Scripts/python.exe vision/tests/integration/click_smoke.py

前置：本地 Chrome/Edge + PyChromeDevTools；脚本自动设置
VISION_ACTIONS_ENABLED=1、VISION_DRY_RUN=0（真实点击）。

流程：observe basic_controls.html → 依次 dry-run 预览 → 真实点击
登录按钮 / 搜索按钮 / 帮助中心链接 / 聚焦输入框 → 校验
executed=True 且 verification_status=passed（页面背景/状态栏/输入框底色变化）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("VISION_ACTIONS_ENABLED", "1")
os.environ.setdefault("VISION_DRY_RUN", "0")
os.environ.setdefault("VISION_ALLOW_FILE_URL", "1")  # A1：受控本地测试页显式开启 file://

from vision.src.perception.pipeline import observe  # noqa: E402
from vision.src.tools.interact import vision_click  # noqa: E402

PAGE_URL = (ROOT / "vision" / "tests" / "pages" / "basic_controls.html").resolve().as_uri()

# (目标文本, 预期动作说明)
CASES = [
    ("登录", "按钮点击"),
    ("搜索", "按钮点击"),
    ("帮助中心", "链接点击"),
    ("请输入用户名", "输入框聚焦"),
]


def main() -> int:
    print(f"页面: {PAGE_URL}")
    obs = observe(page_url=PAGE_URL)
    print(f"观察完成 frame={obs['frame_id'] if isinstance(obs, dict) else obs.frame_id}")
    frame_id = obs["frame_id"] if isinstance(obs, dict) else obs.frame_id
    elements = obs["elements"] if isinstance(obs, dict) else obs.to_dict()["elements"]

    failures = []
    for target, kind in CASES:
        el = next((e for e in elements if target in e["text"]), None)
        if el is None:
            print(f"[SKIP] 未观察到目标: {target}")
            failures.append((target, "未观察到"))
            continue

        # 1) dry-run 预览（不发事件）
        plan = vision_click(frame_id=frame_id, element_id=el["element_id"], dry_run=True)
        print(f"[DRY ] {target}: {plan.get('plan')}")

        # 2) 真实点击
        result = vision_click(frame_id=frame_id, element_id=el["element_id"], dry_run=False)
        status = result.get("verification_status")
        print(f"[CLICK] {target} ({kind}): executed={result.get('executed')} "
              f"status={status} msg={result.get('message')}")
        if not result.get("executed") or status != "passed":
            failures.append((target, result.get("message") or result.get("error")))

    print("-" * 60)
    if failures:
        for target, why in failures:
            print(f"FAILED: {target}: {why}")
        return 1
    print(f"全部 {len(CASES)} 个用例点击成功且验证 passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
