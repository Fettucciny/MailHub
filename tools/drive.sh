#!/bin/bash
# Screenshot one driven scene of the TEST instance's web GUI (tools/testweb/drive.html). drive.sh <out.png> <scene> [WxH]
EDGE="/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
D=$(mktemp -d)
timeout 60 "$EDGE" --headless=new --disable-gpu --hide-scrollbars --user-data-dir="$D" --window-size="${3:-1400,900}" \
  --virtual-time-budget=12000 --screenshot="$1" "http://192.168.50.10:8795/static/test/drive.html?scene=$2" >/dev/null 2>&1
rm -rf "$D"
