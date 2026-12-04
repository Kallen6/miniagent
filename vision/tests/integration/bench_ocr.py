"""P1.8 OCR 基准脚本（显式运行，文件名不含 test_ 前缀，不进入默认测试发现）。

用法（项目根目录）:
    miniagt/Scripts/python.exe vision/tests/integration/bench_ocr.py \
        [--images "vision/artifacts/baseline/*.png"] [--truth truth.json] [--repeat 3]

对基准截图跑整图 OCR，输出 JSON 报告到 vision/artifacts/reports/ocr-baseline-<时间戳>.json，
包含：硬件、paddle/paddleocr 版本、逐图时延与元素数、p50/p95、真值命中情况（可选）。

OCR 结果解析已收敛到 vision/src/perception/ocr_engine.py（P2.4）。
"""
from __future__ import annotations

import argparse
import json
import math
import platform
import statistics
import sys
import time
from datetime import datetime
from importlib.metadata import version as pkg_version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from vision.src.capture.local_image import capture_local_image  # noqa: E402
from vision.src.perception.ocr_engine import recognize as ocr_recognize  # noqa: E402
from vision.src.runtime import ModelMissingError, get_config  # noqa: E402

DEFAULT_GLOB = "vision/artifacts/baseline/*"


def pkg_versions() -> dict:
    versions = {"python": platform.python_version()}
    for name in ("paddlepaddle", "paddleocr"):
        try:
            versions[name] = pkg_version(name)
        except Exception:  # noqa: BLE001
            versions[name] = "unknown"
    return versions


def percentile(sorted_values: list[float], ratio: float) -> float:
    if not sorted_values:
        return 0.0
    idx = max(0, min(len(sorted_values) - 1, math.ceil(ratio * len(sorted_values)) - 1))
    return sorted_values[idx]


def main() -> int:
    parser = argparse.ArgumentParser(description="PaddleOCR 整图基准")
    parser.add_argument("--images", default=DEFAULT_GLOB, help="基准截图 glob")
    parser.add_argument("--truth", default="", help="真值 JSON：{文件名: [期望包含的文本...]}")
    parser.add_argument("--repeat", type=int, default=3, help="每图重复次数（统计 p50/p95）")
    args = parser.parse_args()
    if args.repeat < 1:
        print("repeat 必须 >= 1")
        return 2

    root = ROOT
    image_paths = sorted(
        p for p in root.glob(args.images)
        if p.suffix.lower() in (".png", ".jpg", ".jpeg")
    )
    if not image_paths:
        print(f"未找到基准截图（glob: {args.images}）；先完成 P1.7 生成基准截图")
        return 1

    truth = {}
    if args.truth:
        truth = json.loads(Path(args.truth).read_text(encoding="utf-8"))

    # 预热：首图未计时的一次推理（触发模型加载，依赖缺失在此统一报错）
    try:
        warm_frame = capture_local_image(str(image_paths[0]))
        ocr_recognize(warm_frame)
    except ModelMissingError as exc:
        print(f"[model_missing] {exc}")
        return 1

    image_reports = []
    all_latencies: list[float] = []
    for path in image_paths:
        latencies = []
        elements = []
        frame = capture_local_image(str(path))
        for _ in range(args.repeat):
            t0 = time.perf_counter()
            elements = ocr_recognize(frame)
            latencies.append((time.perf_counter() - t0) * 1000.0)
        all_latencies.extend(latencies)
        texts = [e.text for e in elements]
        expected = truth.get(path.name, None)
        truth_result = None
        if expected is not None:
            hits = [t for t in expected if any(t in x for x in texts)]
            truth_result = {"expected": expected, "hit": hits, "miss": [t for t in expected if t not in hits]}
        image_reports.append({
            "file": str(path.relative_to(root)),
            "width": frame.width,
            "height": frame.height,
            "latency_ms": [round(v, 1) for v in latencies],
            "element_count": len(elements),
            "texts": texts,
            "truth": truth_result,
        })

    sorted_lat = sorted(all_latencies)
    truth_flags = [
        (r["truth"] is not None and not r["truth"]["miss"])
        for r in image_reports if r["truth"] is not None
    ]
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "hardware": {
            "platform": platform.platform(),
            "processor": platform.processor(),
        },
        "versions": pkg_versions(),
        "config": {"ocr_lang": get_config().ocr_lang, "repeat": args.repeat},
        "images": image_reports,
        "summary": {
            "total_images": len(image_reports),
            "total_runs": len(sorted_lat),
            "latency_p50_ms": round(percentile(sorted_lat, 0.50), 1),
            "latency_p95_ms": round(percentile(sorted_lat, 0.95), 1),
            "mean_elements": round(statistics.mean([r["element_count"] for r in image_reports]), 1),
            "truth_all_hit": None if not truth_flags else all(truth_flags),
        },
    }

    reports_dir = get_config().artifact_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    out = reports_dir / f"ocr-baseline-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False))
    print(f"报告已写入: {out.relative_to(root)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
