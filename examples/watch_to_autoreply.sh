#!/usr/bin/env bash
# Connect the JSONL stream from `gf message watch` to a custom reply script.
# Only event=message is handled. Other events (read, new_msg) are ignored.
#
# Usage: ./watch_to_autoreply.sh
# Requires: jq

set -euo pipefail

gf message watch | while IFS= read -r line; do
  event=$(echo "$line" | jq -r '.event // empty')
  [[ "$event" != "message" ]] && continue

  cid=$(echo "$line"        | jq -r '.cid')
  toid=$(echo "$line"       | jq -r '.send_user_id')
  text=$(echo "$line"       | jq -r '.send_message')
  sender=$(echo "$line"     | jq -r '.send_user_name')

  echo "[recv] cid=$cid from=$sender($toid): $text" >&2

  # === Put your reply logic here ===
  reply="你好 $sender，我稍后回复你。"

  gf message send "$cid" "$toid" --text "$reply" >/dev/null
  echo "[reply] → $reply" >&2
done
