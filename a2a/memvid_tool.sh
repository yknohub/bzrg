#!/usr/bin/env bash
set -euo pipefail
export PATH="/root/.nvm/versions/node/v24.21.0/bin:$PATH"
MV="/srv/bzrg/a2a/memory.mv2"
case "${1:-stats}" in
  put)
    shift
    TMPF="$(mktemp)"
    printf "%s\n" "$*" > "$TMPF"
    memvid put "$MV" --input "$TMPF"
    rm -f "$TMPF"
    ;;
  find)
    shift
    memvid find "$MV" --query "$*"
    ;;
  *)
    memvid stats "$MV"
    ;;
esac
