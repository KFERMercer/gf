"""数据目录交给 platformdirs 按系统约定决定。

Linux 走 XDG 基础目录，macOS 用 ~/Library，Windows 用 %LOCALAPPDATA%。
appauthor 传 False，避免 Windows 上多出一层厂商目录。
"""
from __future__ import annotations

from pathlib import Path

from platformdirs import user_cache_dir, user_config_dir, user_state_dir

APP = "gf"


def config_dir() -> Path:
    """配置目录：cookie、设备标识、沙箱会话快照。"""
    return Path(user_config_dir(APP, appauthor=False))


def state_dir() -> Path:
    """状态目录：限流、熔断、token 缓存、锁文件。"""
    return Path(user_state_dir(APP, appauthor=False))


def cache_dir() -> Path:
    """缓存目录：可重建的浏览器 profile。"""
    return Path(user_cache_dir(APP, appauthor=False))
