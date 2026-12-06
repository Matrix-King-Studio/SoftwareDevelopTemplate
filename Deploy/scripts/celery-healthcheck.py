#!/usr/bin/env python3
"""Lightweight Linux /proc liveness check for Celery worker/beat containers.

Avoids installing procps (pgrep) in slim images, avoids `sh -c pgrep -f` self-matching,
and avoids cold-starting Django every 30s (which would spike memory inside small containers).
"""

import os
import sys
from pathlib import Path


def is_celery_role_running(role: str) -> bool:
    self_pid = os.getpid()
    proc = Path("/proc")
    if not proc.is_dir():
        return False
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == self_pid:
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        args = [part.decode("utf-8", errors="ignore") for part in raw.split(b"\x00") if part]
        has_celery = any(Path(arg).name == "celery" or arg == "celery" for arg in args)
        if has_celery and role in args:
            return True
    return False


def main() -> int:
    role = (sys.argv[1] if len(sys.argv) > 1 else os.getenv("CELERY_ROLE", "worker")).strip()
    if role not in {"worker", "beat"}:
        sys.stderr.write(f"Unsupported CELERY_ROLE: {role!r}\n")
        return 2
    if is_celery_role_running(role):
        return 0
    sys.stderr.write(f"Celery {role} process not found\n")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
