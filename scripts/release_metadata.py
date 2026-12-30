"""Check the version contract.

The automated release PR may only change the version, install examples, and release notes.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = {"pyproject.toml", ".release-please-manifest.json", "uv.lock"}
VERSION = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)")


def git(*args: str) -> str:
    """Run `git` with `args` at the repository root and return the stripped output."""
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def locked_self(lock: dict) -> dict:
    """Return the single `gf-cli` entry of the parsed `uv.lock`.

    `uv sync` rewrites its version to match `pyproject.toml`.
    """
    entries = [p for p in lock.get("package", []) if p.get("name") == "gf-cli"]
    if len(entries) != 1:
        raise ValueError("uv.lock 必须恰好包含一个 gf-cli 条目")
    return entries[0]


def normalize(path: str, content: str, version: str):
    """Replace the release version with the literal `VERSION` in file content.

    Parsed files (`pyproject.toml`, `.release-please-manifest.json`, `uv.lock`)
    keep their structure; other files get a plain `gf-cli==<version>` rewrite.
    """
    if path == ".release-please-manifest.json":
        value = json.loads(content)
        value["."] = "VERSION"
        return value
    if path == "pyproject.toml":
        value = tomllib.loads(content)
        value["project"]["version"] = "VERSION"
        return value
    if path == "uv.lock":
        value = tomllib.loads(content)
        locked_self(value)["version"] = "VERSION"
        return value
    return content.replace("gf-cli==" + version, "gf-cli==VERSION")


def check(tag: str = "", base: str = "") -> str:
    """Verify the version contract and return the release version.

    The tag, when given, must match `v<version>`. The base, when given, must be
    a full commit SHA, and the diff from it must touch version files only and
    leave their other content unchanged.
    """
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    if not VERSION.fullmatch(version):
        raise ValueError("发布版本必须是稳定 SemVer")
    if tag and tag != "v" + version:
        raise ValueError("tag 与构建版本不一致；只允许从对应版本 tag 发布")
    if json.loads((ROOT / ".release-please-manifest.json").read_text()) != {".": version}:
        raise ValueError("release-please manifest 与 Python 版本不一致")
    if locked_self(tomllib.loads((ROOT / "uv.lock").read_text()))["version"] != version:
        raise ValueError("uv.lock 中 gf-cli 的版本与 Python 版本不一致")
    if base:
        if not re.fullmatch(r"[0-9a-f]{40}", base):
            raise ValueError("基线必须是完整 commit SHA")
        changed = git("diff", "--name-only", base, "HEAD").splitlines()
        if not changed or set(changed) - ALLOWED:
            raise ValueError("自动发布 PR 包含版本文件范围外的改动")
        old_version = tomllib.loads(git("show", base + ":pyproject.toml"))["project"]["version"]
        if version == old_version:
            raise ValueError("自动发布 PR 没有更新版本")
        for path in changed:
            before = git("show", base + ":" + path)
            after = (ROOT / path).read_text().strip()
            mode = git("ls-tree", "HEAD", path).split()[0]
            if mode != "100644":
                raise ValueError(f"版本文件必须是普通不可执行文件：{path}")
            if normalize(path, before, old_version) != normalize(path, after, version):
                raise ValueError(f"自动发布 PR 修改了非版本内容：{path}")
    return version


def main() -> None:
    """Check the version contract and exit 1 with the reason when it fails."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--tag", default="")
    parser.add_argument("--base", default="")
    args = parser.parse_args()
    try:
        print("Release metadata verified:", check(args.tag, args.base))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Release rejected: {exc}\n")


if __name__ == "__main__":
    main()
