#!/bin/sh
# The only thing the gpubackup SSH key can run (forced command): list dumps or send one.
set -eu
set -f
DIR=/var/backups/gpu-platform
# shellcheck disable=SC2086
set -- ${SSH_ORIGINAL_COMMAND:-}

case "${1:-}" in
  list)
    set +f
    for file in "$DIR"/gpu-platform-[0-9]*.dump; do
      [ -f "$file" ] || continue
      printf '%s %s %s\n' "$(basename "$file")" "$(cat "$file.sha256")" "$(stat -c %s "$file")"
    done
    ;;
  get)
    name="${2:-}"
    case "$name" in
      */*|.*) echo "refused" >&2; exit 2 ;;
      gpu-platform-[0-9]*.dump) exec cat -- "$DIR/$name" ;;
      *) echo "refused" >&2; exit 2 ;;
    esac
    ;;
  *)
    echo "refused" >&2
    exit 2
    ;;
esac
