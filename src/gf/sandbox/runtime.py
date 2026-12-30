"""Run the long-lived sandbox browser process.

The debug endpoint listens on the container loopback only.
"""

from __future__ import annotations

import os
import shutil

from playwright.sync_api import sync_playwright

from gf.core.paths import cache_dir

PROFILE = cache_dir() / "desktop-profile"


def main() -> None:
    """Start the sandbox Chromium with the shared profile on the loopback debug port."""
    profile = PROFILE
    profile.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Chrome treats a container stop as a system shutdown. The next start restores
    # every old tab and opens another one, so tabs pile up and fight for CPU. Clear
    # the tab records only; session cookies come back from the encrypted snapshot.
    shutil.rmtree(profile / "Default" / "Sessions", ignore_errors=True)
    with sync_playwright() as playwright:
        executable = playwright.chromium.executable_path
    os.execv(
        executable,
        [
            executable,
            "--no-sandbox",
            "--remote-debugging-address=127.0.0.1",
            "--remote-debugging-port=9222",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--lang=zh-CN",
            "--window-size=1440,1000",
            "about:blank",
        ],
    )


if __name__ == "__main__":
    main()
