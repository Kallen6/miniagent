#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""旧入口薄壳：实现已拆分至 capture/ 包（config / constants / cdp_scripts /
cdp_client / ui/* / app，见各模块文档）。

本文件仅保持旧命令行入口可用：
    python CdpTools/capture/element_capture_qt.py
等价于（在 CdpTools 目录下）：
    python -m capture.app

依赖：PyQt5、websocket-client（见 CdpTools/requirements-cdp.txt）
"""
import os
import sys

# 以脚本方式运行时 sys.path[0] 是 capture/ 自身；
# capture 包按"以 CdpTools/ 为根的包"组织，需把上级目录加入搜索路径。
_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)

from capture.app import main

if __name__ == "__main__":
    raise SystemExit(main())
