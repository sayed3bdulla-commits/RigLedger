#!/usr/bin/env bash
# Builds the frontend and packs release/gpu-platform.tar.gz. Env files are never included.
set -euo pipefail
cd "$(dirname "$0")/.."
# Windows line endings break the scripts on Linux ("set: pipefail: invalid option name"): refuse them.
crlf=$(find scripts deploy backend/app backend/migrations backend/tests -type f \
  \( -name '*.sh' -o -name '*.py' -o -name '*.service' -o -name '*.timer' -o -name '*.conf' \
     -o -name '*.list' -o -name '*.example' \) -not -path '*/__pycache__/*' \
  -exec grep -lIU "$(printf '\r')" {} + || true)
if [ -n "$crlf" ]; then
  echo "refusing to pack: Windows line endings (CRLF) in:" >&2
  echo "$crlf" >&2
  echo "fix with: sed -i 's/\\r\$//' <file>" >&2
  exit 1
fi
npm --prefix frontend run build > /dev/null
mkdir -p release
tar -czf release/gpu-platform.tar.gz \
  --exclude='./.git' --exclude='./.env' --exclude='./.env.*' --exclude='./.claude' --exclude='./.superpowers' \
  --exclude='./release' \
  --exclude='node_modules' --exclude='.venv' --exclude='__pycache__' --exclude='.pytest_cache' \
  --exclude='.ruff_cache' --exclude='*.egg-info' --exclude='*.tsbuildinfo' \
  --exclude='*.bak-before-lan' .
echo "release/gpu-platform.tar.gz: $(stat -c %s release/gpu-platform.tar.gz) bytes"
