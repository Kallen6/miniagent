"""视觉 Agent 工具注册入口（P3.2）。

register_vision_tools() 受 `VISION_TOOLS_ENABLED` 控制：
- 未启用（默认）→ 不注册任何视觉工具，基础服务行为与原有一致；
- 启用 → 导入 vision.src.tools.observe（`@tool` 导入即注册），并注册
  `vision_operator` 角色 Prompt（先观察、按 element_id 选择、不编造坐标）。

调用方（main.py / demo/start_demo.py）需在 uvicorn 启动前调用本函数；
agent/.env 的加载在此触发（agent.llm.agent 导入即 load_dotenv），
保证 VISION_* 可写在 agent/.env 中生效。
"""
from __future__ import annotations

import logging

logger = logging.getLogger("miniagent")

_REGISTERED = False

_VISION_OPERATOR_PROMPT = (
    "你是视觉操作 Agent，可以调用 vision_observe / vision_extract 观察截图或网页，"
    "调用 vision_click 点击页面元素。工作规则：\n"
    "1. 先观察再行动：回答视觉问题或点击前必须先调用 vision_observe / vision_extract，"
    "不得凭空猜测页面内容或元素坐标。\n"
    "2. 引用元素 ID：需要定位或点击时，引用最新观察结果中的 element_id 与 frame_id，"
    "绝不编造坐标或文本；信息不足（元素缺失/歧义/过期）时重新观察。\n"
    "3. 点击流程：vision_click 默认 dry_run=True 只返回轨迹计划；真实点击由用户通过"
    " VISION_ACTIONS_ENABLED=1 且 VISION_DRY_RUN=0 开启。收到 out_of_bounds 时按返回的"
    "滚动建议滚动页面后重新观察；收到 stale_frame 时必须重新观察，不得复用旧帧。\n"
    "4. 验证优先：点击返回 verification_status 为 failed/unknown 时重新观察确认页面状态，"
    "不要盲目重复点击；不要把“事件已发送”当作操作成功。\n"
    "5. 输出有界：观察结果含 bbox_px（原截图像素坐标 [x1,y1,x2,y2]）与置信度，"
    "转述时保持坐标原样；结果 truncated=true 时调整过滤条件重新观察。"
)


def register_vision_tools() -> bool:
    """按开关注册视觉工具；返回是否实际注册。

    幂等：重复调用不会重复注册（模块导入一次即装饰一次）。
    """
    global _REGISTERED

    # 先导入 agent.llm.agent 触发 agent/.env 加载，保证 VISION_* 可从 .env 读取
    from agent.llm.agent import create_llm  # noqa: F401
    from agent.llm.prompts import register_prompt

    from ..runtime import VisionConfig

    # 读新鲜配置而非缓存单例：注册时才反映当前环境（含测试 patch 的环境变量）
    cfg = VisionConfig()
    if not cfg.tools_enabled:
        logger.info("视觉工具未启用（VISION_TOOLS_ENABLED=0），跳过注册")
        return False
    if _REGISTERED:
        return True

    try:
        from . import interact, observe

        observe.register()   # vision_observe / vision_extract（public=True）
        interact.register()  # vision_click（public=False，不进对外工具表）
    except ImportError as exc:
        logger.warning("视觉工具注册失败（依赖缺失）: %s", exc)
        return False

    register_prompt("vision_operator", _VISION_OPERATOR_PROMPT)
    _REGISTERED = True
    logger.info("视觉工具已注册: vision_observe / vision_extract / vision_click（角色 vision_operator）")
    return True
