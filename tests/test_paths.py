"""数据目录按系统约定解析。Linux 走 XDG，其它系统交给 platformdirs 决定。"""
from __future__ import annotations

import sys

import pytest

from gf.core import paths

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="XDG 规范只在 Linux 生效")

CASES = [
    ("XDG_CONFIG_HOME", paths.config_dir, ".config/gf"),
    ("XDG_STATE_HOME", paths.state_dir, ".local/state/gf"),
    ("XDG_CACHE_HOME", paths.cache_dir, ".cache/gf"),
]


@pytest.mark.parametrize(("variable", "resolve", "relative"), CASES)
def test_xdg_directories(monkeypatch, tmp_path, variable, resolve, relative):
    monkeypatch.setenv(variable, str(tmp_path / "custom"))
    assert resolve() == tmp_path / "custom" / "gf"

    # 相对路径按规范忽略，不能让凭据写进当前工作目录。
    monkeypatch.setenv(variable, "relative")
    assert resolve() == tmp_path / relative

    monkeypatch.delenv(variable)
    assert resolve() == tmp_path / relative
