#!/bin/bash
# MailHub server deploy, run on Unraid (deploy.py copies this folder to $SRC and runs it).
#   deploy.sh [server] [spam] [assistant] [bridge]     (default: server)
# server: MailHub-Server (web GUI, API, sync).  spam: MailHub-Spam (embedding model, CPU).
# assistant: Assistant, the household model on the GPU (llama.cpp + Qwen3.5-4B, always loaded), used by
#   MailHub (calendar, Junk review) and Home Assistant.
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

# iPhone pushes: the team's APNs key, shared with DeskWidget's relay (read-only), and its key id / team id in
# $APPDATA/apns.env (MAILHUB_APNS_KEY_ID=…, MAILHUB_APNS_TEAM_ID=…), kept on the server, not in this repo.
APNS_KEY_DIR=/mnt/user/appdata/deskwidget-relay/secrets
APNS=()
if [ -f "$APPDATA/apns.env" ] && [ -f "$APNS_KEY_DIR/apns.p8" ]; then
  APNS=(--env-file "$APPDATA/apns.env" -v "$APNS_KEY_DIR:/apns:ro")
fi

deploy_server() {
  mkdir -p "$APPDATA/server"
  chown 99:100 "$APPDATA/server"
  cp "$SRC/my-MailHub-Server.xml" "$TEMPLATES/"
  docker build -q -t local/mailhub-server:latest "$SRC/core" >/dev/null
  docker rm -f MailHub-Server >/dev/null 2>&1 || true
  docker run -d --name=MailHub-Server "${COMMON[@]}" -e HOST_CONTAINERNAME=MailHub-Server \
    -l net.unraid.docker.icon=$ICONS/mailhub.png -l net.unraid.docker.webui='http://[IP]:[PORT:8793]/' \
    -e MAILHUB_EMBED_URL=http://172.17.0.1:8794 -e MAILHUB_BRIDGE_URL=http://172.17.0.1:8790 \
    -e MAILHUB_LLM_URL=http://172.17.0.1:8796 \
    -p 8793:8080/tcp -v "$APPDATA/server:/data:rw" -v "$APPDATA/bridge:/bridge:ro" "${APNS[@]}" \
    local/mailhub-server:latest >/dev/null
  echo "MailHub-Server deployed"
}

deploy_spam() {
  # the embedding model on the CPU (2 threads); no GPU since 2026-12-06
  cp "$SRC/my-MailHub-Spam.xml" "$TEMPLATES/"
  docker build -q -t local/mailhub-spam:latest "$SRC/spam" >/dev/null
  docker rm -f MailHub-Spam >/dev/null 2>&1 || true
  docker run -d --name=MailHub-Spam "${COMMON[@]}" -e HOST_CONTAINERNAME=MailHub-Spam \
    -l net.unraid.docker.icon=$ICONS/mailhub-spam.png -e EMBED_THREADS=2 \
    -p 172.17.0.1:8794:8794/tcp local/mailhub-spam:latest >/dev/null
  echo "MailHub-Spam deployed"
}

# The household assistant model. The llama.cpp image is re-tagged locally (local/llama-server:<build>) so
# Unraid's auto-update never swaps it underneath; to upgrade, pull ghcr.io/ggml-org/llama.cpp:server-cuda,
# change LLAMA_BUILD, deploy. The CUDA kernel cache lives in appdata: the first start after a new image
# compiles kernels for this GPU (~1 min), later starts reuse them.
ASSISTANT=/mnt/cache/appdata/assistant
LLAMA_BUILD=b13024
ASSISTANT_MODEL=Qwen3.5-4B-Q4_K_M.gguf
deploy_assistant() {
  mkdir -p "$ASSISTANT/models" "$ASSISTANT/cache"
  cp "$SRC/my-Assistant.xml" "$TEMPLATES/"
  if ! docker image inspect local/llama-server:$LLAMA_BUILD >/dev/null 2>&1; then
    docker pull -q ghcr.io/ggml-org/llama.cpp:server-cuda >/dev/null
    docker tag ghcr.io/ggml-org/llama.cpp:server-cuda local/llama-server:$LLAMA_BUILD
  fi
  [ -f "$ASSISTANT/models/$ASSISTANT_MODEL" ] || { echo "missing $ASSISTANT/models/$ASSISTANT_MODEL" >&2; exit 1; }
  docker rm -f Assistant >/dev/null 2>&1 || true
  # two request slots of 8192 tokens (a mail job and a home request at once); thinking off (fast answers);
  # q8 KV cache: Qwen3.5 keeps a cache in only 8 of its 32 layers, so this is ~0.3 GB
  docker run -d --name=Assistant "${COMMON[@]}" -e HOST_CONTAINERNAME=Assistant --runtime=nvidia \
    -e NVIDIA_VISIBLE_DEVICES=$GPU -e NVIDIA_DRIVER_CAPABILITIES=compute,utility \
    -e CUDA_CACHE_PATH=/cache/nv -e CUDA_CACHE_MAXSIZE=2147483648 \
    -p 172.17.0.1:8796:8080/tcp -v "$ASSISTANT/models:/models:ro" -v "$ASSISTANT/cache:/cache:rw" \
    local/llama-server:$LLAMA_BUILD \
    -m "/models/$ASSISTANT_MODEL" --alias assistant -ngl 99 -c 16384 -np 2 -fa on -ctk q8_0 -ctv q8_0 \
    --jinja --chat-template-kwargs '{"enable_thinking":false}' --host 0.0.0.0 --port 8080 --no-webui >/dev/null
  for _ in $(seq 1 180); do
    curl -s -m 2 http://172.17.0.1:8796/health | grep -q '"ok"' && break
    sleep 1
  done
  # one tiny request so the CUDA kernels are compiled before anyone waits for an answer
  curl -s -m 300 http://172.17.0.1:8796/v1/chat/completions -H 'Content-Type: application/json' \
    -d '{"messages":[{"role":"user","content":"hi"}],"max_tokens":4}' >/dev/null || true
  grep -qx Assistant /var/lib/docker/unraid-autostart || sed -i '/^MailHub-Spam$/i Assistant' /var/lib/docker/unraid-autostart
  echo "Assistant deployed"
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
  XPI=$PROFILE/extensions/mailhub-bridge@mailhub.local.xpi
  mkdir -p "$APPDATA/bridge" "$PROFILE/extensions"
  chown 99:100 "$APPDATA/bridge" "$PROFILE/extensions"
  cp "$SRC/my-MailHub-Thunderbird.xml" "$SRC/my-MailHub-Bridge.xml" "$TEMPLATES/"
  restart_tb=0
  if ! cmp -s "$SRC/thunderbird-user.js" "$PROFILE/user.js"; then
    install -o 99 -g 100 -m 644 "$SRC/thunderbird-user.js" "$PROFILE/user.js"
    restart_tb=1
  fi
  before=$(sha256sum "$XPI" 2>/dev/null || true)
  # the add-on under an earlier id (renamed 2026-12-16): Thunderbird would load both
  for old in "$PROFILE"/extensions/mailhub-bridge@*.xpi; do
    if [ -f "$old" ] && [ "$old" != "$XPI" ]; then rm -f "$old"; restart_tb=1; fi
  done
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
    assistant) deploy_assistant ;;
    bridge) deploy_bridge ;;
    thunderbird) deploy_thunderbird ;;
    *) echo "unknown target: $t" >&2; exit 2 ;;
  esac
done
docker ps --filter name=MailHub --filter name=Assistant --format '{{.Names}}: {{.Status}}'
