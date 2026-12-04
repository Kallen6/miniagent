"""PaddleOCR 引擎适配与结果标准化（P2.4）。

职责：
- Frame.png_bytes → OpenCV 解码 → engine.predict（引擎由 runtime.get_ocr_engine 懒加载）；
- OCRResult（paddleocr 3.x）→ Element 标准化，element_id 按检测顺序 e1..N 分配；
- 推理加锁（Paddle predictor 非线程安全）；空结果返回 []，不视为错误。

注意：适配器面向 paddleocr 3.x predict() 结构（本机锁定 3.8.0）；
坐标统一为原截图像素坐标 bbox_px=[x1,y1,x2,y2]。
"""
from __future__ import annotations

import logging
import threading

from ..runtime import ModelMissingError, VisionConfig, get_ocr_engine
from ..schemas import ERR_OCR_FAILED, Element, Frame

logger = logging.getLogger("miniagent")

_INFER_LOCK = threading.Lock()


class OCRInferenceError(RuntimeError):
    """OCR 推理失败；code 供工具层映射错误码（ocr_failed）。"""

    def __init__(self, message: str, code: str = ERR_OCR_FAILED):
        super().__init__(message)
        self.code = code


def _poly_to_bbox(points) -> list[int]:
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))]


def _decode_image(png_bytes: bytes):
    """PNG/JPEG 字节 → BGR ndarray（cv2 延迟导入，保持模块可离线导入）。"""
    try:
        import cv2
        import numpy as np
    except ImportError as exc:  # pragma: no cover
        raise OCRInferenceError(f"缺少 OpenCV/numpy（paddleocr 依赖）: {exc}") from exc
    arr = np.frombuffer(png_bytes, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise OCRInferenceError("图片解码失败（cv2.imdecode 返回空）")
    return img


def standardize_results(results) -> list[Element]:
    """paddleocr 3.x predict 结果 → Element 列表；id 按顺序 e1..N。"""
    elements: list[Element] = []
    for res in results:
        texts = res.get("rec_texts") or []
        scores = res.get("rec_scores") or []
        boxes = res.get("rec_boxes")
        polys = res.get("rec_polys")
        for i, text in enumerate(texts):
            if boxes is not None:
                b = boxes[i]
                bbox = [int(b[0]), int(b[1]), int(b[2]), int(b[3])]
            elif polys is not None:
                bbox = _poly_to_bbox(polys[i])
            else:
                bbox = [0, 0, 0, 0]
            score = float(scores[i]) if i < len(scores) else 0.0
            elements.append(
                Element(
                    element_id=f"e{len(elements) + 1}",
                    text=str(text),
                    bbox_px=bbox,
                    confidence=score,
                )
            )
    return elements


def recognize(frame: Frame, config: VisionConfig | None = None) -> list[Element]:
    """整帧 OCR：返回全部检测元素（未过滤，id e1..N）。

    引擎缺失抛 ModelMissingError（runtime）；解码/推理失败抛 OCRInferenceError。
    """
    engine = get_ocr_engine(config)
    img = _decode_image(frame.png_bytes)
    try:
        with _INFER_LOCK:
            results = engine.predict(img)
    except ModelMissingError:
        raise
    except OCRInferenceError:
        raise
    except Exception as exc:  # noqa: BLE001  统一映射为 ocr_failed
        raise OCRInferenceError(f"OCR 推理失败: {exc}") from exc
    elements = standardize_results(results)
    logger.info("OCR frame=%s elements=%d", frame.frame_id, len(elements))
    return elements
