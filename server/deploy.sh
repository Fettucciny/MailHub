#!/bin/bash
# MailHub server deploy, run on Unraid (deploy.py copies this folder to $SRC and runs it).
#   deploy.sh [server] [spam] [bridge]     (default: server)
# server: MailHub-Server (web GUI, API, sync).  spam: MailHub-Spam (GPU model).
# bridge: the older Thunderbird bridge, kept only as a fallback for accounts MailHub can't sign in to.
set -euo pipefail

SRC=/mnt/user/appdata/mailhub/src
APPDATA=/mnt/user/appdata/mailhub
TEMPLATES=/boot/config/plugins/dockerMan/templates-user
ICONS=https://raw.githubusercontent.com/Fettucciny/MailHub/main/server/icons
GPU=GPU-64dee857-c843-6d35-1141-6dd6061a477d
COMMON=(-e TZ=America/Chicago -e HOST_OS=Unraid -e HOST_HOSTNAME=Tower -l net.unraid.docker.managed=dockerman
        --net=bridge --restart=unless-stopped)

build_test() {
  # the code under test, for tools/test_reset.sh (MailHub-Test); the live server's image is untouched
  docker build -q -t local/mailhub-server:test "$SRC/core" >/dev/null
  echo "test image built"
}

deploy_server() {
  mkdir -p "$APPDATA/server"
  chown 99:100 "$APPDATA/server"
  cp "$SRC/my-MailHub-Server.xml" "$TEMPLATES/"
  docker build -q -t local/mailhub-server:latest "$SRC/core" >/dev/null
  docker rm -f MailHub-Server >/dev/null 2>&1 || true
  docker run -d --name=MailHub-Server "${COMMON[@]}" -e HOST_CONTAINERNAME=MailHub-Server \
    -l net.unraid.docker.icon=$ICONS/mailhub.png -l net.unraid.docker.webui='http://[IP]:[PORT:8793]/' \
    -e MAILHUB_EMBED_URL=http://172.17.0.1:8794 -e MAILHUB_BRIDGE_URL=http://172.17.0.1:8790 \
    -p 8793:8080/tcp -v "$APPDATA/server:/data:rw" -v "$APPDATA/bridge:/bridge:ro" \
    local/mailhub-server:latest >/dev/null
  echo "MailHub-Server deployed"
}

deploy_spam() {
  mkdir -p "$APPDATA/models"
  chown 99:100 "$APPDATA/models"
  cp "$SRC/my-MailHub-Spam.xml" "$TEMPLATES/"
  docker build -q -t local/mailhub-spam:latest "$SRC/spam" >/dev/null
  docker rm -f MailHub-Spam >/dev/null 2>&1 || true
  docker run -d --name=MailHub-Spam "${COMMON[@]}" -e HOST_CONTAINERNAME=MailHub-Spam --runtime=nvidia \
    -l net.unraid.docker.icon=$ICONS/mailhub-spam.png \
    -e NVIDIA_VISIBLE_DEVICES=$GPU -e NVIDIA_DRIVER_CAPABILITIES=compute,utility \
    -p 172.17.0.1:8794:8794/tcp -v "$APPDATA/models:/llm:rw" local/mailhub-spam:latest >/dev/null
  echo "MailHub-Spam deployed"
}

deploy_thunderbird() {
  # Thunderbird holds accounts MailHub can't sign in to (Illinois). Its web page is HTTPS with a login:
  # the user sets the password once with `docker exec -it MailHub-Thunderbird webauth-user add mailhub`
  # (stored as a bcrypt hash in /config/webauth-htpasswd; until then nobody can log in).
  cp "$SRC/my-MailHub-Thunderbird.xml" "$TEMPLATES/"
  docker rm -f MailHub-Thunderbird >/dev/null 2>&1 || true
  docker run -d --name=MailHub-Thunderbird "${COMMON[@]}" -e HOST_CONTAINERNAME=MailHub-Thunderbird \
    -l net.unraid.docker.webui='https://[IP]:[PORT:5800]/' \
    -l net.unraid.docker.icon=https://raw.githubusercontent.com/jlesage/docker-templates/master/jlesage/images/thunderbird-icon.png \
    -e USER_ID=99 -e GROUP_ID=100 -e KEEP_APP_RUNNING=1 -e ENABLE_CJK_FONT=1 -e DISPLAY_WIDTH=1600 -e DISPLAY_HEIGHT=1000 \
    -e SECURE_CONNECTION=1 -e WEB_AUTHENTICATION=1 -e WEB_AUTHENTICATION_TOKEN_VALIDITY_TIME=720 \
    --shm-size=512m -p 5800:5800/tcp -v "$APPDATA/thunderbird:/config:rw" jlesage/thunderbird:latest >/dev/null
  echo "MailHub-Thunderbird deployed"
}

deploy_bridge() {
  PROFILE=$APPDATA/thunderbird/profile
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
  docker run -d --name=MailHub-Bridge "${COMMON[@]}" -e HOST_CONTAINERNAME=MailHub-Bridge \
    -l net.unraid.docker.icon=$ICONS/mailhub-bridge.png \
    -p 172.17.0.1:8790:8790/tcp -p 172.17.0.1:8791:8791/tcp \
    -v "$APPDATA/bridge:/data:rw" -v "$PROFILE/extensions:/xpi:rw" \
    local/mailhub-bridge:latest >/dev/null
  for _ in $(seq 1 40); do
    docker logs MailHub-Bridge 2>&1 | grep -q "bridge listening" && break
    sleep 0.5
  done
  if [ "$(sha256sum "$XPI" 2>/dev/null || true)" != "$before" ]; then restart_tb=1; fi
  if [ "$restart_tb" = 1 ]; then
    docker restart MailHub-Thunderbird >/dev/null
    echo "Thunderbird restarted to load the add-on"
  fi
}

targets=("$@")
[ ${#targets[@]} -eq 0 ] && targets=(server)
for t in "${targets[@]}"; do
  case "$t" in
    server) deploy_server ;;
    test) build_test ;;
    spam) deploy_spam ;;
    bridge) deploy_bridge ;;
    thunderbird) deploy_thunderbird ;;
    *) echo "unknown target: $t" >&2; exit 2 ;;
  esac
done
docker ps --filter name=MailHub --format '{{.Names}}: {{.Status}}'
