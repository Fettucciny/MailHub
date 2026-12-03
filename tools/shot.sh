#!/bin/bash
# Screenshot the TEST instance's web GUI with headless Edge (time-limited). shot.sh <out.png> [WxH] [then]
EDGE="/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
D=$(mktemp -d)
timeout 60 "$EDGE" --headless=new --disable-gpu --hide-scrollbars --user-data-dir="$D" --window-size="${2:-1400,900}" \
  --virtual-time-budget=9000 --screenshot="$1" "http://192.168.50.10:8795/static/test/testlogin.html?then=${3:-}" >/dev/null 2>&1
rm -rf "$D"
