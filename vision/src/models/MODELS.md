# 本地视觉模型清单

> 本目录存放下载到本地的模型权重与缓存，不入库（见根 `.gitignore` 的 `vision/src/models/*`）；本文件是目录内唯一入库的清单。
> 运行时通过 `VISION_MODEL_DIR` + `PADDLE_PDX_CACHE_HOME` 重定向缓存目录（已实测生效）。

## PaddleOCR（MVP）

| 用途 | 模型 | 版本/来源 | 本地路径 | SHA256 | 下载时间 |
|---|---|---|---|---|---|
| 文字检测（默认 mobile） | PP-OCRv5_mobile_det | paddleocr 3.8.0 官方模型 | `vision/src/models/official_models/PP-OCRv5_mobile_det/` | 待补 | 2026-12-04 |
| 文字识别（默认 mobile） | PP-OCRv5_mobile_rec | paddleocr 3.8.0 官方模型 | `vision/src/models/official_models/PP-OCRv5_mobile_rec/` | 待补 | 2026-12-04 |
| 文字检测（可选 medium） | PP-OCRv6_medium_det | paddleocr 3.8.0 官方模型 | `vision/src/models/official_models/PP-OCRv6_medium_det/` | 待补 | 2026-12-04 |
| 文字识别（可选 medium） | PP-OCRv6_medium_rec | paddleocr 3.8.0 官方模型 | `vision/src/models/official_models/PP-OCRv6_medium_rec/` | 待补 | 2026-12-04 |

变体切换：`VISION_OCR_VARIANT=mobile|medium`（默认 mobile；切换见 `vision/src/runtime.py::_OCR_MODEL_VARIANTS`）。

## 运行环境实测（2026-12-04，Windows，Python 3.12.10，paddlepaddle 3.3.1 CPU）

- `enable_mkldnn=False` 必须：MKLDNN/PIR 路径抛 NotImplementedError（见 runtime.py 注释）
- PP-OCRv6_medium：1280x720 ≈8.6s，2560x1440 ≈27.9s（无 MKLDNN 纯 CPU 太慢）
- **PP-OCRv5_mobile（默认）**：800x600 ≈1.8s，1280x720 ≈2.3s，2560x1440 ≈5.3s
- 识别质量：测试页 6 个真实文本全部命中（含低对比度、placeholder）；图标笔画产生少量噪声字符（`*`/`-`/`C`），待过滤策略处理
- 基准报告：`vision/artifacts/reports/ocr-baseline-20261204-172711.json`

## 约定

- 权重、缓存、导出模型一律不提交；
- 更换模型版本时更新本表，并在 `vision/reference/` 的基准报告中注明；
- 官方模型许可见 PaddleOCR 仓库说明。
