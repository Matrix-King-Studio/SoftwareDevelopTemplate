#!/usr/bin/env python3
"""Invoked over SSH; credentials arrive exclusively through standard input."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Deploy.lib.common import DeployError, redact
from Deploy.lib.config import Config
from Deploy.lib.remote import RemoteDeployer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("update", "rollback", "check"))
    parser.add_argument("environment")
    parser.add_argument("--component", choices=("all", "frontend", "backend"), default="all")
    parser.add_argument("--version")
    arguments = parser.parse_args()
    config = None
    try:
        packet = json.load(sys.stdin)
        config = Config(
            arguments.environment, {**packet["config"], **packet.get("credentials", {})}
        )
        result = RemoteDeployer(config, Path(__file__).resolve().parents[2]).execute(
            arguments.action, arguments.component, arguments.version, packet.get("metadata")
        )
        print(json.dumps({"status": "ok", "releaseId": result["releaseId"]}))
        return 0
    except (DeployError, ValueError, OSError) as exc:
        print(redact(str(exc), config.credentials().values() if config else ()), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
