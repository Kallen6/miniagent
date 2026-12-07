"""vision_click（P4.5）：按最新观察的 frame_id + element_id 视觉点击。

- `public=False`：不进入对外工具表（/api/v1 已修复为 include_private=False）；
- 双重安全门：`VISION_ACTIONS_ENABLED=0` 拒绝真实执行；`VISION_DRY_RUN=1`（默认）
  强制 dry-run——两者需同时开启才发送真实事件；
- 陈旧帧拦截：FrameStore TTL 过期/容量淘汰 → stale_frame；frame_id 未知 →
  frame_not_found；element_id 缺失 → element_not_found；页面 URL 已离开观察地址 → stale_frame；
- 目标越界 → out_of_bounds（附滚动建议，Agent 滚动后重新观察）；
- 执行流程：解析目标 → CSS 坐标 → 轨迹计划 → CDP 鼠标事件 → 重截图 → verify_click。
"""
from __future__ import annotations

import logging

from agent.agent_tools.build_tools import tool

from ..actions import coordinates, mouse, verifier
from ..capture import cdp_capture
from ..capture.base import CaptureError
from ..perception.ocr_engine import OCRInferenceError
from ..perception.pipeline import save_frame_artifact
from ..runtime import FRAME_STORE, ModelMissingError, VisionConfig, get_config
from ..schemas import (
    ERR_ACTION_DISABLED,
    ERR_CAPTURE_FAILED,
    ERR_ELEMENT_NOT_FOUND,
    ERR_FRAME_NOT_FOUND,
    ERR_INTERNAL,
    ERR_MODEL_MISSING,
    ERR_OCR_FAILED,
    ERR_STALE_FRAME,
    VERIFICATION_UNKNOWN,
    ActionResult,
    error_result,
)

logger = logging.getLogger("miniagent")

_CFG: VisionConfig = get_config()
_TIMEOUT: float = 60.0

_ERROR_CODE = {
    ModelMissingError: ERR_MODEL_MISSING,
    CaptureError: ERR_CAPTURE_FAILED,
    OCRInferenceError: ERR_OCR_FAILED,
}

_CLICK_DESC = (
    "视觉点击：对最近一次 vision_observe/vision_extract 返回的 frame_id + element_id "
    "执行鼠标移动与点击（CDP 页面输入）。默认 dry_run=True 只返回轨迹计划；"
    "真实点击需 VISION_ACTIONS_ENABLED=1 且 VISION_DRY_RUN=0。"
    "目标不在视口时返回滚动建议；页面已离开观察地址或帧过期时返回 stale_frame，请重新观察。"
)
_CLICK_PARAMS = {
    "frame_id": "观察结果返回的 frame_id（必填）",
    "element_id": "观察结果中的目标 element_id（必填）",
    "dry_run": "true=仅返回轨迹计划不发送事件（默认）；false=执行真实点击",
    "session": "可选：会话命名空间，需与观察时一致（多任务隔离）",
}


def _error_result(exc: Exception) -> dict:
    for exc_type, code in _ERROR_CODE.items():
        if isinstance(exc, exc_type):
            return error_result(code, str(exc))
    return error_result(ERR_INTERNAL, f"未预期异常: {exc}")


def _error_for_lookup(reason: str, frame_id: str, element_id: str) -> dict:
    """FrameStore 查询原因 → 结构化错误。"""
    if reason == "expired":
        return error_result(ERR_STALE_FRAME, f"帧 {frame_id} 已过期（TTL），请重新观察页面")
    if reason == "element_missing":
        return error_result(
            ERR_ELEMENT_NOT_FOUND,
            f"帧 {frame_id} 中不存在元素 {element_id}；请以最新观察结果中的 element_id 重试",
        )
    return error_result(ERR_FRAME_NOT_FOUND, f"帧 {frame_id} 不存在，请先调用 vision_observe 观察页面")


def vision_click(frame_id: str, element_id: str, dry_run: bool = True, session: str = "") -> dict:
    """按 frame_id + element_id 执行视觉点击；返回 ActionResult 字典。"""
    cfg = VisionConfig()  # 读新鲜配置：安全开关可随时通过环境变量调整
    frame, element, reason = FRAME_STORE.get_element(frame_id, element_id, session=session)
    if frame is None or element is None:
        return _error_for_lookup(reason, frame_id, element_id)
    if not frame.page_url:
        return error_result(
            ERR_CAPTURE_FAILED,
            "该 frame 来自本地图片，无法执行页面点击；请先用 vision_observe 对 page_url 观察",
        )

    effective_dry = bool(dry_run) or cfg.dry_run
    if not cfg.actions_enabled and not effective_dry:
        return error_result(
            ERR_ACTION_DISABLED,
            "VISION_ACTIONS_ENABLED=0，禁止真实点击；可 dry_run=True 预览轨迹计划",
        )

    try:
        # 陈旧帧检查：只探查当前标签页，不导航（页面已离开观察地址则拒绝）
        tab = cdp_capture.peek_current_tab()
        if tab is None or tab.url != frame.page_url:
            return error_result(
                ERR_STALE_FRAME,
                f"页面已离开观察时的地址（当前: {getattr(tab, 'url', None) or '无会话'}），请重新观察",
            )
        cdp_session = tab.session  # property（CdpSession）；与 session 参数（命名空间）区分

        target = coordinates.resolve_click_target(element.bbox_px, frame.dpr, frame.viewport)
        if not target.in_viewport:
            return coordinates.out_of_bounds_error(target)

        start = (frame.viewport.get("width", 0) / 2.0, frame.viewport.get("height", 0) / 2.0)
        plan = mouse.build_plan((target.css_x, target.css_y), start_css=start)
        action_result = {
            "frame_id": frame.frame_id,
            "element_id": element.element_id,
            "requested_action": "click",
            "target_css": {"x": target.css_x, "y": target.css_y},
            "plan": plan.summary(),
        }

        if effective_dry:
            result = ActionResult(
                frame_id=frame.frame_id,
                element_id=element.element_id,
                requested_action="click",
                executed=False,
                dry_run=True,
                verification_status=VERIFICATION_UNKNOWN,
                message=f"dry-run 计划：{plan.summary()}; "
                        f"真实执行需 VISION_ACTIONS_ENABLED=1 且 VISION_DRY_RUN=0",
            )
            out = result.to_dict()
            out["target_css"] = action_result["target_css"]
            out["plan"] = action_result["plan"]
            return out

        mouse.dispatch_click(cdp_session, plan)
        after = cdp_capture.capture_cdp_page(
            frame.page_url, port=cfg.cdp_port, headless=cfg.cdp_headless,
            allow_file=cfg.allow_file_url,
        )
        status, message, ratio = verifier.verify_click(frame, after, element.bbox_px)
        new_ref = save_frame_artifact(after, cfg)
        result = ActionResult(
            frame_id=frame.frame_id,
            element_id=element.element_id,
            requested_action="click",
            executed=True,
            dry_run=False,
            verification_status=status,
            message=f"{message}（差异率 {ratio:.4f}）",
            new_frame_ref=new_ref,
        )
        out = result.to_dict()
        out["target_css"] = action_result["target_css"]
        return out
    except (ModelMissingError, CaptureError, OCRInferenceError) as exc:
        return _error_result(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("vision_click 未预期失败")
        return _error_result(exc)


def register() -> None:
    """注册 vision_click（由 tools/__init__.register_vision_tools 在开关开启时调用）。"""
    tool(
        description=_CLICK_DESC,
        param_descriptions=_CLICK_PARAMS,
        timeout=_TIMEOUT,
        slow=True,
        public=False,
    )(vision_click)
