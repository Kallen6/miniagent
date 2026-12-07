"""启动配置层：应用目录、浏览器定位、launch config 读写（无 UI 依赖）。"""
from __future__ import annotations

import json
import os
import sys


# 应用目录：源码运行时就是脚本目录；打包成 exe 后必须换成 exe 所在目录——
# onefile 的 __file__ 指向临时解压目录（退出即删），配置/用户数据写进去会丢。
HERE = (os.path.dirname(os.path.abspath(sys.executable))
        if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__)))

# Chromium 系浏览器的常见安装位置（Edge 同样支持 CDP，作为兜底）
BROWSER_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    r"C:\Program Files\Google\Chrome Beta\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def find_browser() -> str:
    """找可用的 Chromium 系浏览器：先常见安装路径，再查注册表 App Paths。"""
    for path in BROWSER_CANDIDATES:
        if path and os.path.exists(path):
            return path
    try:
        import winreg
    except Exception:
        return ""
    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(root, key) as handle:
                value = winreg.QueryValue(handle, None)
            if value and os.path.exists(value):
                return value
        except Exception:
            continue
    return ""


# 机器上已有的"调试用 profile"目录。优先复用它们，因为里面通常带着
# 登录态、代理/证书配置、已装的扩展——换一个全新目录等于开一个干净浏览器，
# 会出现登录态丢失、甚至配置不同导致上不了网的情况。
LEGACY_PROFILE_DIRS = (
    r"D:\chrome_debug_temp",
    r"D:\chrome_debug",
    r"D:\chrome_temp",
    r"C:\chrome_debug_temp",
)

def writable_dir() -> str:
    """放"上次参数/用户数据"的可写目录。

    源码运行时就是脚本目录（行为不变）；打包成 exe 后 exe 可能在 Program Files
    这类只读位置，所以数据统一放到 %LOCALAPPDATA%\\ElementCapture。
    """
    if not getattr(sys, "frozen", False):
        return HERE
    base = os.path.join(os.path.expandvars(r"%LOCALAPPDATA%"), "ElementCapture")
    try:
        os.makedirs(base, exist_ok=True)
        return base
    except Exception:
        return HERE


DATA_DIR = writable_dir()
LAUNCH_CONFIG_PATH = os.path.join(DATA_DIR, "_launch_config.json")


def default_profile_dir(port: int) -> str:
    """默认用户数据目录：优先复用已存在的调试 profile，否则按端口在数据目录下新建。"""
    for path in LEGACY_PROFILE_DIRS:
        if os.path.isdir(path):
            return path
    return os.path.join(DATA_DIR, "_user_data", str(port))


def load_launch_config() -> dict:
    """读取上次用过的启动参数，省得每次重填。"""
    try:
        with open(LAUNCH_CONFIG_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_launch_config(data: dict) -> None:
    """写入启动配置。合并式更新：启动设置对话框只提交浏览器相关字段，
    不能把 library_path（当前元素库）这类其它键抹掉。"""
    merged = load_launch_config()
    merged.update(data)
    try:
        with open(LAUNCH_CONFIG_PATH, "w", encoding="utf-8") as handle:
            json.dump(merged, handle, ensure_ascii=False, indent=2)
    except Exception:
        pass
