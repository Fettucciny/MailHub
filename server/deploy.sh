#!/bin/bash
# MailHub server deploy, run on Unraid (deploy.py copies this folder to $SRC and runs it).
# Builds the bridge image, (re)creates the MailHub-Bridge container, lets Thunderbird load the
# bridge add-on, and restarts Thunderbird only if the add-on or its prefs changed.
set -euo pipefail

SRC=/mnt/user/appdata/mailhub/src
APPDATA=/mnt/user/appdata/mailhub
PROFILE=$APPDATA/thunderbird/profile
TEMPLATES=/boot/config/plugins/dockerMan/templates-user
XPI=$PROFILE/extensions/mailhub-bridge@jerry-joy.com.xpi

mkdir -p "$APPDATA/bridge" "$PROFILE/extensions"
chown 99:100 "$APPDATA/bridge" "$PROFILE/extensions"
cp "$SRC/my-MailHub-Thunderbird.xml" "$SRC/my-MailHub-Bridge.xml" "$TEMPLATES/"

restart_tb=0
if ! cmp -s "$SRC/thunderbird-user.js" "$PROFILE/user.js"; then
  install -o 99 -g 100 -m 644 "$SRC/thunderbird-user.js" "$PROFILE/user.js"
  restart_tb=1
fi
before=$(sha256sum "$XPI" 2>/dev/null || true)

docker build -q -t local/mailhub-bridge:latest "$SRC/bridge" >/dev/null
docker rm -f MailHub-Bridge >/dev/null 2>&1 || true
docker run -d --name=MailHub-Bridge --net=bridge --restart=unless-stopped \
  -e TZ=America/Chicago -e HOST_OS=Unraid -e HOST_HOSTNAME=Tower -e HOST_CONTAINERNAME=MailHub-Bridge \
  -l net.unraid.docker.managed=dockerman \
  -p 8790:8790/tcp -p 172.17.0.1:8791:8791/tcp \
  -v "$APPDATA/bridge:/data:rw" -v "$PROFILE/extensions:/xpi:rw" \
  local/mailhub-bridge:latest >/dev/null

# the bridge writes the add-on on start, before it starts listening
for _ in $(seq 1 40); do
  docker logs MailHub-Bridge 2>&1 | grep -q "bridge listening" && break
  sleep 0.5
done
if [ "$(sha256sum "$XPI" 2>/dev/null || true)" != "$before" ]; then restart_tb=1; fi

if [ "$restart_tb" = 1 ]; then
  docker restart MailHub-Thunderbird >/dev/null
  echo "Thunderbird restarted to load the add-on"
fi
docker ps --filter name=MailHub --format '{{.Names}}: {{.Status}}'
