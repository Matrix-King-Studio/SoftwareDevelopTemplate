"""Container readiness probe using the Python standard library."""

import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


def main():
    request = Request(
        "http://127.0.0.1:8000/health/",
        headers={"Host": os.getenv("HEALTHCHECK_HOST", "127.0.0.1")},
    )
    try:
        # Internal readiness must reach this container even when HTTP_PROXY is configured.
        with build_opener(ProxyHandler({})).open(request, timeout=12) as response:
            body = json.load(response)
        ready = (
            body.get("status") == "ok"
            and body.get("version") == os.getenv("APP_VERSION", "dev")
            and body.get("checks") == {"database": "ok", "redis": "ok"}
        )
    except (
        HTTPError,
        URLError,
        TimeoutError,
        OSError,
        ValueError,
        TypeError,
        AttributeError,
    ):
        ready = False
    if not ready:
        print("Backend readiness check failed", file=sys.stderr)
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
