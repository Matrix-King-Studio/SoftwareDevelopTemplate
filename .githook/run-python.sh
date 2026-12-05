#!/bin/sh

exec_python() {
  minimum_version='import sys; sys.exit(sys.version_info < (3, 10))'
  candidates='python3 python'
  if [ "${OS:-}" = Windows_NT ]; then
    if command -v py >/dev/null 2>&1 && py -3 -c "$minimum_version" >/dev/null 2>&1; then
      exec py -3 -X utf8 "$@"
    fi
    candidates='python python3'
  fi

  for candidate in $candidates; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c "$minimum_version" >/dev/null 2>&1; then
      exec "$candidate" -X utf8 "$@"
    fi
  done

  printf 'Git hooks require Python 3.10 or newer on PATH.\n' >&2
  exit 1
}
