"""vision_observe / vision_extract Agent 工具（P3.1）。

- `@tool` 导入即注册；由 tools/__init__.register_vision_tools() 在
  VISION_TOOLS_ENABLED=1 时导入本模块（未启用 / 依赖缺失时不注册）。
- 输出有界：元素列表超长时逐步裁剪至安全字符预算（MAX_TOOL_RESULT - 1000），
  完整结果落 artifacts/results/<frame_id>.json 并在输出中给出 full_result_ref。
- 错误映射：ModelMissingError→model_missing、CaptureError→capture_failed、
  OCRInferenceError→ocr_failed、其余→internal_error；不向 LLM 泄露堆栈。
"""
from __future__ import annotations

import json
import logging

from agent.agent_tools.build_tools import tool
from agent.task.runner import MAX_TOOL_RESULT

from ..capture.base import CaptureError
from ..perception import pipeline
from ..perception.ocr_engine import OCRInferenceError
from ..runtime import ModelMissingError, VisionConfig, get_config
from ..schemas import (
    ERR_CAPTURE_FAILED,
    ERR_INTERNAL,
    ERR_MODEL_MISSING,
    ERR_OCR_FAILED,
    error_result,
)

logger = logging.getLogger("miniagent")

# 观察工具超时（注册时读取；tools/__init__ 已确保 agent/.env 先加载）
_CFG: VisionConfig = get_config()
_TIMEOUT: float = _CFG.observe_timeout
_SAFE_BUDGET = MAX_TOOL_RESULT - 1000  # 6000 字符截断线以下留余量

_ERROR_CODE = {
    ModelMissingError: ERR_MODEL_MISSING,
    CaptureError: ERR_CAPTURE_FAILED,
    OCRInferenceError: ERR_OCR_FAILED,
}


def _error_result(exc: Exception) -> dict:
    for exc_type, code in _ERROR_CODE.items():
        if isinstance(exc, exc_type):
            return error_result(code, str(exc))
    return error_result(ERR_INTERNAL, f"未预期异常: {exc}")


def _relative(path) -> str:
    try:
        return str(path.resolve().relative_to(pipeline.PROJECT_ROOT)).replace("\\", "/")
    except ValueError:
        return str(path)


def _save_full_result(cfg: VisionConfig, full: dict) -> str:
    """完整观察结果落盘 artifacts/results/<frame_id>.json，返回相对引用。"""
    results_dir = cfg.artifact_dir / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    path = results_dir / f"{full['frame_id']}.json"
    path.write_text(json.dumps(full, ensure_ascii=False, indent=1), encoding="utf-8")
    return _relative(path)


def _bounded_observation(obs, cfg: VisionConfig | None = None) -> dict:
    """有界输出：超预算时按序裁剪元素，truncated 置 True；完整结果写产物。"""
    cfg = cfg or _CFG
    full = obs.to_dict()
    payload = {
        "frame_id": full["frame_id"],
        "coordinate_space": full["coordinate_space"],
        "width": full["width"],
        "height": full["height"],
        "screenshot_ref": full["screenshot_ref"],
        "page_url": full.get("page_url", ""),
        "total": full["total"],
        "truncated": full["truncated"],
        "elements": full["elements"],
        "returned": len(full["elements"]),
    }
    while payload["elements"] and len(json.dumps(payload, ensure_ascii=False)) > _SAFE_BUDGET:
        payload["elements"].pop()
        payload["returned"] = len(payload["elements"])
        payload["truncated"] = True
    payload["full_result_ref"] = _save_full_result(cfg, full)
    return payload


def _check_source(image_path: str, page_url: str) -> dict | None:
    if not image_path and not page_url:
        return error_result(ERR_CAPTURE_FAILED, "需要 image_path 或 page_url 之一")
    if image_path and page_url:
        return error_result(ERR_CAPTURE_FAILED, "image_path 与 page_url 只能二选一")
    return None


_OBSERVE_DESC = (
    "视觉观察：对本地截图(image_path)或网页(page_url)运行 PaddleOCR，"
    "返回带原图坐标(bbox_px)的结构化文本元素列表，可直接据此定位按钮/链接/文字。"
    "image_path 与 page_url 必须二选一；contains 按文本子串过滤；"
    "region_px=[x1,y1,x2,y2] 按元素中心所在区域过滤；limit 限制返回条数。"
)
_OBSERVE_PARAMS = {
    "image_path": "本地截图路径（PNG/JPEG），与 page_url 二选一",
    "page_url": "网页地址（http/https/file），与 image_path 二选一",
    "contains": "可选：仅返回文本包含该关键词的元素",
    "region_px": "可选：[x1,y1,x2,y2]，仅返回中心落在该区域的元素",
    "limit": "可选：最多返回的元素条数",
    "session": "可选：会话命名空间（多任务隔离），点击时需与观察一致",
}

_EXTRACT_DESC = (
    "视觉提取：在本地截图(image_path)或网页(page_url)中查找目标文本，"
    "返回匹配元素的文本、坐标(bbox_px)、置信度与 element_id。"
    "适合“提取页面上某个按钮/字段文字”类任务；找不到时返回 matched=0。"
)
_EXTRACT_PARAMS = {
    "target": "要查找的目标文本（必填）",
    "image_path": "本地截图路径，与 page_url 二选一",
    "page_url": "网页地址（http/https/file），与 image_path 二选一",
    "region_px": "可选：[x1,y1,x2,y2]，仅返回中心落在该区域的元素",
}

_EXTRACT_PARAMS["session"] = "可选：会话命名空间（多任务隔离）"


def vision_observe(
    image_path: str = "",
    page_url: str = "",
    contains: str = "",
    region_px: list | None = None,
    limit: int | None = None,
    session: str = "",
) -> dict:
    invalid = _check_source(image_path, page_url)
    if invalid is not None:
        return invalid
    try:
        obs = pipeline.observe(
            image_path=image_path or None,
            page_url=page_url or None,
            contains=contains or None,
            region_px=region_px,
            limit=limit,
            session=session,
        )
        return _bounded_observation(obs)
    except (ModelMissingError, CaptureError, OCRInferenceError) as exc:
        return _error_result(exc)
    except Exception as exc:  # noqa: BLE001  兜底：不向 LLM 抛裸异常
        logger.exception("vision_observe 未预期失败")
        return _error_result(exc)


def vision_extract(
    target: str,
    image_path: str = "",
    page_url: str = "",
    region_px: list | None = None,
    session: str = "",
) -> dict:
    if not target.strip():
        return error_result(ERR_CAPTURE_FAILED, "target 不能为空")
    invalid = _check_source(image_path, page_url)
    if invalid is not None:
        return invalid
    try:
        obs = pipeline.observe(
            image_path=image_path or None,
            page_url=page_url or None,
            contains=target,
            region_px=region_px,
            session=session,
        )
        cfg = _CFG
        full = obs.to_dict()
        full_result_ref = _save_full_result(cfg, full)
        matches = [e for e in full["elements"] if target in e["text"]]
        payload = {
            "frame_id": full["frame_id"],
            "target": target,
            "matched": len(matches),
            "matches": matches,
            "total": full["total"],
            "truncated": full["truncated"],
            "screenshot_ref": full["screenshot_ref"],
            "full_result_ref": full_result_ref,
        }
        while payload["matches"] and len(json.dumps(payload, ensure_ascii=False)) > _SAFE_BUDGET:
            payload["matches"].pop()
            payload["matched"] = len(payload["matches"])
            payload["truncated"] = True
        return payload
    except (ModelMissingError, CaptureError, OCRInferenceError) as exc:
        return _error_result(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("vision_extract 未预期失败")
        return _error_result(exc)


def register() -> None:
    """把 vision_observe / vision_extract 注册进全局工具表。

    由 tools/__init__.register_vision_tools() 在开关开启时调用；
    不在模块导入时注册，保证未启用/未注册状态下导入本模块无副作用。
    """
    tool(
        description=_OBSERVE_DESC,
        param_descriptions=_OBSERVE_PARAMS,
        timeout=_TIMEOUT,
        slow=True,
    )(vision_observe)
    tool(
        description=_EXTRACT_DESC,
        param_descriptions=_EXTRACT_PARAMS,
        timeout=_TIMEOUT,
        slow=True,
    )(vision_extract)
