"""Emit a candidate for the bot release PR, then merge it after verifying the SHA."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess


def gh(*args: str):
    """Run `gh` with `args` and return its decoded JSON output."""
    return json.loads(subprocess.check_output(["gh", *args], text=True))


def output(**values) -> None:
    """Append the values as `key=value` lines to the `GITHUB_OUTPUT` file."""
    with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
        for key, value in values.items():
            stream.write(f"{key}={value}\n")


def require(condition: bool, message: str) -> None:
    """Raise `ValueError` with `message` when `condition` is false."""
    if not condition:
        raise ValueError(message)


def merge_subject(title: str) -> str:
    """Strip the `[skip ci]` suffix and check the title is a release PR title."""
    subject = title.removesuffix(" [skip ci]")
    require(bool(re.fullmatch(r"chore\(main\): release \d+\.\d+\.\d+", subject)), "无效的发布标题")
    return subject


def pull(number: int):
    """Fetch release PR `number` and reject one that fails the release guards.

    The PR must be authored by `github-actions[bot]`, target `main` in this
    repository, come from a `release-please--` branch, carry the
    `autorelease: pending` label, and have a full 40-character head SHA.
    """
    repo = os.environ["GITHUB_REPOSITORY"]
    pr = gh("api", f"repos/{repo}/pulls/{number}")
    require(pr["user"]["login"] == "github-actions[bot]", "发布 PR 必须由 Actions 生成")
    require(
        pr["base"]["ref"] == "main" and pr["head"]["repo"]["full_name"] == repo, "错误的仓库或基线"
    )
    require(pr["head"]["ref"].startswith("release-please--"), "错误的发布分支")
    require("autorelease: pending" in {x["name"] for x in pr["labels"]}, "缺少发布标记")
    require(bool(re.fullmatch(r"[0-9a-f]{40}", pr["head"]["sha"])), "无效的候选 SHA")
    return pr


def main() -> None:
    """Emit the verified release candidate in `prepare` mode, merge it in `merge` mode.

    `prepare` writes the number, head SHA, base SHA, and version for later
    steps. `merge` re-checks the head SHA and `main` before squash merging.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["prepare", "merge"])
    args = parser.parse_args()
    if args.mode == "prepare":
        data = json.loads(os.environ["RELEASE_PR"])
        pr = pull(int(data["number"]))
        require(pr["state"] == "open" and not pr["draft"], "候选不是可合并发布 PR")
        require(
            pr["title"] == data["title"] and pr["head"]["ref"] == data["headBranchName"],
            "候选与发布程序输出不一致",
        )
        versions = re.findall(r"\b\d+\.\d+\.\d+\b", data["title"])
        require(len(versions) == 1, "发布标题必须包含唯一版本")
        output(
            number=pr["number"], sha=pr["head"]["sha"], base=pr["base"]["sha"], version=versions[0]
        )
        return
    number = int(os.environ["RELEASE_PR_NUMBER"])
    expected = os.environ["RELEASE_PR_SHA"]
    base = os.environ["RELEASE_BASE_SHA"]
    pr = pull(number)
    require(pr["head"]["sha"] == expected, "候选已更新，须重新验证")
    repo = os.environ["GITHUB_REPOSITORY"]
    current = gh("api", f"repos/{repo}/git/ref/heads/main")["object"]["sha"]
    require(current == base, "main 已更新，须重新生成发布 PR")
    subprocess.run(
        [
            "gh",
            "pr",
            "merge",
            str(number),
            "--repo",
            repo,
            "--squash",
            "--match-head-commit",
            expected,
            "--subject",
            merge_subject(pr["title"]),
            "--body",
            f"Release metadata validated at {expected}.",
        ],
        check=True,
    )
    print(f"Validated release PR #{number} merged")


if __name__ == "__main__":
    main()
