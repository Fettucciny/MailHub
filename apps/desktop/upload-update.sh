#!/bin/bash
# Build step (apps.yml): hand a signed app build to the MailHub server, which offers it to the installed apps as an
# update (server/core/mailhub/app_updates.py).
#   MAILHUB_PUBLIC_URL=… MAILHUB_UPLOAD_KEY=… upload-update.sh <platform> <version> <file>
# <file>.sig is the signature Tauri wrote next to it (TAURI_SIGNING_PRIVATE_KEY). Without the URL or the key
# (a fork, say) nothing is uploaded.
set -euo pipefail
platform=$1 version=$2 file=$3
if [ -z "${MAILHUB_PUBLIC_URL:-}" ] || [ -z "${MAILHUB_UPLOAD_KEY:-}" ]; then
  echo "::warning::no MAILHUB_PUBLIC_URL or MAILHUB_UPLOAD_KEY: update not uploaded"
  exit 0
fi
name=$(basename "$file")
sig=$(tr -d '\r\n' < "$file.sig")
code=$(curl -sS -o upload-answer.txt -w "%{http_code}" --retry 3 --retry-all-errors --max-time 600 -X POST \
  -H "X-MailHub: 1" -H "X-Upload-Key: $MAILHUB_UPLOAD_KEY" -H "X-Signature: $sig" \
  -H "Content-Type: application/octet-stream" --data-binary "@$file" \
  "${MAILHUB_PUBLIC_URL%/}/api/app/upload?platform=$platform&version=$version&file=$name")
if [ "$code" != "200" ]; then
  echo "::error::upload of $name failed: HTTP $code $(head -c 300 upload-answer.txt)"
  exit 1
fi
echo "::notice::$name ($platform $version) uploaded as an update"
