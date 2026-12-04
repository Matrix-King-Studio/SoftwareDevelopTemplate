#!/usr/bin/env python3
"""Invoked over SSH; credentials and backend.env arrive exclusively through standard input."""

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
    parser.add_argument("action", choices=("update", "rollback", "check", "sync-env"))
    parser.add_argument("environment")
    parser.add_argument("--component", choices=("all", "frontend", "backend"), default="all")
    parser.add_argument("--version")
    arguments = parser.parse_args()
    config = None
    deployer = None
    try:
        packet = json.load(sys.stdin)
        config = Config(
            arguments.environment, {**packet["config"], **packet.get("credentials", {})}
        )
        deployer = RemoteDeployer(
            config,
            Path(__file__).resolve().parents[2],
            backend_env=packet.get("backendEnv"),
        )
        if arguments.action == "sync-env":
            result = deployer.sync_env()
        else:
            state = deployer.execute(
                arguments.action, arguments.component, arguments.version, packet.get("metadata")
            )
            result = {"status": "ok", "releaseId": state["releaseId"]}
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (DeployError, ValueError, OSError) as exc:
        secrets = deployer.secret_values if deployer else []
        if config:
            secrets = [*secrets, *config.credentials().values()]
        print(redact(str(exc), secrets), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
