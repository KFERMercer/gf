#!/bin/bash
set -euo pipefail
umask 077
for base in "${XDG_CONFIG_HOME:-$HOME/.config}" "${XDG_STATE_HOME:-$HOME/.local/state}" "${XDG_CACHE_HOME:-$HOME/.cache}"; do
    mkdir -p "$base/gf"
    chmod 700 "$base/gf"
done
# The display is local to this container. Stale locks must not block a restart.
rm -f /tmp/.X1-lock /tmp/.X11-unix/X1
children=()
cleanup() {
    if ((${#children[@]})); then
        kill -TERM "${children[@]}" 2>/dev/null || true
        wait "${children[@]}" 2>/dev/null || true
    fi
}
trap cleanup EXIT
trap 'exit 0' TERM INT
Xvfb :1 -screen 0 1440x1000x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &
children+=("$!")
for attempt in $(seq 1 100); do
    if xdpyinfo -display :1 >/dev/null 2>&1; then break; fi
    sleep 0.1
done
xdpyinfo -display :1 >/dev/null
fluxbox >/tmp/fluxbox.log 2>&1 &
children+=("$!")
# Chrome leaves singleton locks behind after an abnormal stop. Clear them, but
# keep the profile, which holds the login state.
rm -f "${XDG_CACHE_HOME:-$HOME/.cache}/gf/desktop-profile/SingletonLock" \
    "${XDG_CACHE_HOME:-$HOME/.cache}/gf/desktop-profile/SingletonCookie" \
    "${XDG_CACHE_HOME:-$HOME/.cache}/gf/desktop-profile/SingletonSocket"
python -m gf.sandbox.runtime >/tmp/browser.log 2>&1 &
children+=("$!")
python - <<'PY'
import time
from urllib.request import ProxyHandler, build_opener
opener = build_opener(ProxyHandler({}))
deadline = time.monotonic() + 20
while time.monotonic() < deadline:
    try:
        with opener.open("http://127.0.0.1:9222/json/version", timeout=1) as response:
            if response.status == 200:
                break
    except OSError:
        time.sleep(0.1)
else:
    raise SystemExit("Sandbox browser did not become ready")
PY
x11vnc -display :1 -forever -shared -nopw -localhost -rfbport 5900 >/tmp/vnc.log 2>&1 &
children+=("$!")
websockify --web=/usr/share/novnc 6080 localhost:5900 >/tmp/novnc.log 2>&1 &
children+=("$!")
wait -n "${children[@]}"
