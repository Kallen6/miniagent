"""观察管线编排（P2.5/P2.6）：截图 → OCR → 过滤 → 截图产物 → FrameStore 登记。

对外统一入口 observe()：
- 输入：现成 Frame 或 image_path（离线路径）；
- 过滤：contains（文本子串）、region_px（元素中心落在区域内）、limit（返回条数上限）；
- 登记全部检测元素到 FRAME_STORE（含被过滤掉的，保证 frame_id+element_id 可追溯）；
- 输出 Observation（有界、无 base64，screenshot_ref 指向本地产物）。

错误传播约定：CaptureError / ModelMissingError / OCRInferenceError 原样抛出，
由工具层（P3）统一转换为 error_result。
"""
from __future__ import annotations

import logging
from pathlib import Path

from ..capture import cdp_capture, local_image
from ..capture.base import CaptureError
from ..runtime import FRAME_STORE, VisionConfig, get_config
from ..schemas import Element, Observation
from . import ocr_engine

logger = logging.getLogger("miniagent")

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _center_in_region(element: Element, region) -> bool:
    cx, cy = element.center_px
    x1, y1, x2, y2 = (float(v) for v in region)
    return x1 <= cx <= x2 and y1 <= cy <= y2


def filter_elements(
    elements: list[Element],
    contains: str | None = None,
    region_px: list | None = None,
) -> list[Element]:
    """按关键词（子串）与区域（元素中心）过滤；返回原列表子集，不改 id。"""
    selected = elements
    if contains:
        key = str(contains).strip()
        if key:
            selected = [e for e in selected if key in e.text]
    if region_px:
        selected = [e for e in selected if _center_in_region(e, region_px)]
    return selected


def save_frame_artifact(frame, config: VisionConfig) -> str:
    """截图落盘 artifacts/frames/<frame_id>.png，返回相对项目根的引用路径。"""
    frames_dir = Path(config.artifact_dir) / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    path = frames_dir / f"{frame.frame_id}.png"
    path.write_bytes(frame.png_bytes)
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def observe(
    *,
    frame=None,
    image_path: str | None = None,
    page_url: str | None = None,
    contains: str | None = None,
    region_px: list | None = None,
    limit: int | None = None,
    session: str = "",
    config: VisionConfig | None = None,
) -> Observation:
    """完整观察：捕获（本地图片 / CDP 页面 / 现成 Frame）→ OCR → 过滤 → 产物与登记。

    输入优先级：frame > page_url > image_path；limit 缺省取 config.max_elements，
    超过上限截断并置 truncated=True。session 非空时帧归入该会话命名空间（A2 隔离）。
    """
    cfg = config or get_config()
    if frame is None:
        if page_url:
            frame = cdp_capture.capture_cdp_page(
                page_url, port=cfg.cdp_port, headless=cfg.cdp_headless,
                allow_file=cfg.allow_file_url,
            )
        elif image_path:
            frame = local_image.capture_local_image(image_path, cfg)
        else:
            raise CaptureError("需要 frame / image_path / page_url 之一")

    raw = ocr_engine.recognize(frame, cfg)
    total = len(raw)
    selected = filter_elements(raw, contains=contains, region_px=region_px)

    truncated = False
    max_n = cfg.max_elements if limit is None else max(0, int(limit))
    if len(selected) > max_n:
        selected = selected[:max_n]
        truncated = True

    screenshot_ref = save_frame_artifact(frame, cfg)
    FRAME_STORE.put(frame, raw, session=session)

    observation = Observation(
        frame_id=frame.frame_id,
        width=frame.width,
        height=frame.height,
        screenshot_ref=screenshot_ref,
        elements=selected,
        total=total,
        truncated=truncated,
        page_url=frame.page_url,
    )
    logger.info(
        "observe frame=%s total=%d returned=%d truncated=%s",
        frame.frame_id, total, len(selected), truncated,
    )
    return observation
