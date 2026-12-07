"""视觉运行时：VISION_* 配置读取、OCR 引擎懒加载单例、FrameStore。

设计要点：
- 所有 VISION_* 配置仅在本模块读取并集中校验，非法值回退默认并告警；
- OCR 引擎懒加载：未安装 paddleocr 时抛 ModelMissingError，工具层转换为
  model_missing 结构化错误，保证基础服务在未安装视觉依赖时不受影响；
- FrameStore 进程内单例：frame_id -> Frame + element 映射，容量 + TTL 双限制，
  线程安全；expired 墓碑用于区分 stale_frame 与 frame_not_found。
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .schemas import Element, Frame

logger = logging.getLogger("miniagent")

DEFAULT_OBSERVE_TIMEOUT = 120.0
DEFAULT_MAX_ELEMENTS = 80
DEFAULT_MAX_IMAGE_BYTES = 20 * 1024 * 1024
DEFAULT_FRAME_CAPACITY = 50
DEFAULT_FRAME_TTL = 600.0


def _env_bool(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in ("1", "true", "yes")


def _env_num(value: str | None, default: float, cast: Callable[[str], float]) -> float:
    if value is None or not value.strip():
        return default
    try:
        return cast(value.strip())
    except ValueError:
        logger.warning("VISION 配置非法值 %r，回退默认 %s", value, default)
        return default


class VisionConfig:
    """VISION_* 配置；测试可直接 VisionConfig(env={...}) 注入，不走单例。"""

    def __init__(self, env: dict | None = None):
        env = os.environ if env is None else env
        self.tools_enabled = _env_bool(env.get("VISION_TOOLS_ENABLED"), False)
        self.model_dir = Path(
            env.get("VISION_MODEL_DIR")
            or Path(__file__).resolve().parent / "models"
        )
        self.artifact_dir = Path(
            env.get("VISION_ARTIFACT_DIR")
            or Path(__file__).resolve().parent.parent / "artifacts"
        )
        self.ocr_lang = (env.get("VISION_OCR_LANG") or "ch").strip() or "ch"
        self.ocr_variant = (env.get("VISION_OCR_VARIANT") or "mobile").strip().lower() or "mobile"
        self.actions_enabled = _env_bool(env.get("VISION_ACTIONS_ENABLED"), False)
        self.dry_run = _env_bool(env.get("VISION_DRY_RUN"), True)
        self.cdp_port = int(_env_num(env.get("VISION_CDP_PORT"), 9335, float))
        self.cdp_headless = _env_bool(env.get("VISION_CDP_HEADLESS"), True)
        # A1 安全边界：file:// 页面默认禁用（本地测试页需显式开启）
        self.allow_file_url = _env_bool(env.get("VISION_ALLOW_FILE_URL"), False)
        # A1 图片路径白名单（分号分隔）；artifact_dir 始终允许，无需重复配置
        raw_dirs = (env.get("VISION_ALLOWED_IMAGE_DIRS") or "").strip()
        self.allowed_image_dirs = [
            Path(p.strip()) for p in raw_dirs.split(";") if p.strip()
        ] if raw_dirs else []
        self.observe_timeout = _env_num(env.get("VISION_OBSERVE_TIMEOUT"), DEFAULT_OBSERVE_TIMEOUT, float)
        self.max_elements = int(_env_num(env.get("VISION_MAX_ELEMENTS"), DEFAULT_MAX_ELEMENTS, float))
        self.max_image_bytes = int(_env_num(env.get("VISION_MAX_IMAGE_BYTES"), DEFAULT_MAX_IMAGE_BYTES, float))

    def ensure_dirs(self) -> None:
        self.model_dir.mkdir(parents=True, exist_ok=True)
        self.artifact_dir.mkdir(parents=True, exist_ok=True)


_config: VisionConfig | None = None
_config_lock = threading.Lock()


def get_config(env: dict | None = None) -> VisionConfig:
    """进程内配置单例；显式传入 env 时返回独立实例（便于测试）。"""
    global _config
    if env is not None:
        return VisionConfig(env)
    if _config is None:
        with _config_lock:
            if _config is None:
                _config = VisionConfig()
    return _config


class ModelMissingError(RuntimeError):
    """paddleocr/paddlepaddle 未安装或初始化失败；工具层映射为 model_missing。"""


def _prepare_model_cache_env(config: VisionConfig) -> None:
    """尽力把模型缓存重定向到 VISION_MODEL_DIR（paddleocr 2.x / 3.x 环境变量不同）。"""
    try:
        config.model_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("模型目录创建失败，使用 paddleocr 默认缓存位置: %s", exc)
        return
    model_str = str(config.model_dir)
    os.environ.setdefault("PADDLEOCR_HOME", model_str)          # paddleocr 2.x
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", model_str)   # paddleocr 3.x (PaddleX)


_ocr_lock = threading.Lock()
_ocr_engine = None

# 模型变体：mobile 为 MVP 默认（本机实测 1280x720 ≈2.3s），
# medium（PP-OCRv6）质量相当但慢约 4 倍，留作可选（VISION_OCR_VARIANT=medium）。
_OCR_MODEL_VARIANTS: dict[str, dict] = {
    "mobile": {
        "text_detection_model_name": "PP-OCRv5_mobile_det",
        "text_recognition_model_name": "PP-OCRv5_mobile_rec",
    },
    "medium": {},
}


def get_ocr_engine(config: VisionConfig | None = None):
    """懒加载 PaddleOCR 引擎单例（线程安全）。

    enable_mkldnn=False：paddlepaddle 3.3.1 + PP-OCR 系列在 MKLDNN/PIR 路径
    推理抛 NotImplementedError（onednn_instruction.cc），关闭后 CPU 推理正常
    （2026-12-04 实测，见 vision/reference 阶段记录）。
    """
    global _ocr_engine
    if _ocr_engine is not None:
        return _ocr_engine
    cfg = config or get_config()
    model_args = _OCR_MODEL_VARIANTS.get(cfg.ocr_variant)
    if model_args is None:
        raise ModelMissingError(
            f"未知 VISION_OCR_VARIANT: {cfg.ocr_variant}（可选: mobile/medium）"
        )
    with _ocr_lock:
        if _ocr_engine is not None:
            return _ocr_engine
        _prepare_model_cache_env(cfg)
        try:
            from paddleocr import PaddleOCR  # 延迟导入：未安装时基础服务不受影响
        except ImportError as exc:
            raise ModelMissingError(f"paddleocr 未安装或导入失败: {exc}") from exc
        try:
            kwargs: dict = {
                "use_doc_orientation_classify": False,
                "use_doc_unwarping": False,
                "use_textline_orientation": False,
                "enable_mkldnn": False,
            }
            if model_args:
                kwargs.update(model_args)   # 指定模型名时 lang 被忽略
            else:
                kwargs["lang"] = cfg.ocr_lang
            try:
                engine = PaddleOCR(**kwargs)
            except TypeError:
                engine = PaddleOCR(lang=cfg.ocr_lang)
        except Exception as exc:  # noqa: BLE001  模型下载/初始化失败统一视为 model_missing
            raise ModelMissingError(f"PaddleOCR 初始化失败: {exc}") from exc
        _ocr_engine = engine
        logger.info("PaddleOCR 引擎初始化完成 variant=%s lang=%s", cfg.ocr_variant, cfg.ocr_lang)
        return _ocr_engine


def reset_ocr_engine() -> None:
    """测试/重载用：清空 OCR 引擎单例。"""
    global _ocr_engine
    with _ocr_lock:
        _ocr_engine = None


@dataclass
class FrameEntry:
    """FrameStore 中的一条缓存：Frame + element_id -> Element 映射。

    session 为非空字符串时属于该会话命名空间（A2 任务隔离）：
    其他会话 lookup/get_element 视为 unknown（不可见）；空串为全局帧（向后兼容）。
    """

    frame: Frame
    elements: dict
    stored_at: float
    session: str = ""


class FrameStore:
    """进程内 Frame 缓存：容量 + TTL 双限制，线程安全。

    lookup/get_element 返回 reason ∈ {"ok", "expired", "unknown", "element_missing"}：
    - expired：frame_id 曾存在但已过 TTL 或被容量淘汰（工具层映射 stale_frame）；
    - unknown：从未见过该 frame_id（映射 frame_not_found）；
    - element_missing：Frame 有效但 element_id 不存在（映射 element_not_found）。
    """

    def __init__(
        self,
        capacity: int = DEFAULT_FRAME_CAPACITY,
        ttl: float = DEFAULT_FRAME_TTL,
        clock: Callable[[], float] = time.monotonic,
    ):
        if capacity <= 0:
            raise ValueError("capacity 必须为正整数")
        if ttl <= 0:
            raise ValueError("ttl 必须为正数")
        self._capacity = capacity
        self._ttl = ttl
        self._clock = clock
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, FrameEntry] = OrderedDict()
        self._expired: OrderedDict[str, float] = OrderedDict()

    def put(self, frame: Frame, elements: list[Element], session: str = "") -> FrameEntry:
        """登记一帧观察结果；同 frame_id 重复 put 时覆盖并刷新时间。

        session 非空时归入该会话命名空间，其他会话不可见。
        """
        mapping = {e.element_id: e for e in elements}
        entry = FrameEntry(frame=frame, elements=mapping, stored_at=self._clock(), session=session or "")
        with self._lock:
            self._entries.pop(frame.frame_id, None)
            self._entries[frame.frame_id] = entry
            self._expired.pop(frame.frame_id, None)
            while len(self._entries) > self._capacity:
                evicted = self._entries.popitem(last=False)[1]
                self._expired[evicted.frame.frame_id] = evicted.stored_at
                while len(self._expired) > self._capacity:
                    self._expired.popitem(last=False)
        return entry

    def lookup(
        self, frame_id: str, now: float | None = None, session: str = ""
    ) -> tuple[FrameEntry | None, str]:
        now = self._clock() if now is None else now
        with self._lock:
            entry = self._entries.get(frame_id)
            if entry is None:
                if frame_id in self._expired:
                    return None, "expired"
                return None, "unknown"
            # A2 会话隔离：其他会话的帧按 unknown 处理（不泄露存在性）
            if entry.session and entry.session != (session or ""):
                return None, "unknown"
            if now - entry.stored_at > self._ttl:
                self._entries.pop(frame_id, None)
                self._expired[frame_id] = entry.stored_at
                while len(self._expired) > self._capacity:
                    self._expired.popitem(last=False)
                return None, "expired"
            return entry, "ok"

    def get_element(
        self, frame_id: str, element_id: str, now: float | None = None, session: str = ""
    ) -> tuple[Frame | None, Element | None, str]:
        """定位 frame 内元素；reason 同 lookup，元素缺失时为 element_missing。"""
        entry, reason = self.lookup(frame_id, now, session=session)
        if entry is None:
            return None, None, reason
        element = entry.elements.get(element_id)
        if element is None:
            return None, None, "element_missing"
        return entry.frame, element, "ok"

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._expired.clear()


FRAME_STORE = FrameStore()
