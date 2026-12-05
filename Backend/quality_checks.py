"""Run backend quality checks from the Backend directory with uv."""

import argparse
import os
import subprocess
import sys
from pathlib import Path


def run_checks(checks: list[str]) -> int:
    test_labels = ["Backend/apps"]
    if Path("tests").is_dir():
        test_labels.append("tests")
    tests = ["manage.py", "test", *test_labels]
    test_env = os.environ | {"DJANGO_SETTINGS_MODULE": "Backend.settings.unittest"}
    commands = {
        "lint": [(["-m", "ruff", "check", "."], None)],
        "typecheck": [(["-m", "mypy"], None)],
        "test": [(tests, test_env)],
        "coverage": [
            (["-m", "coverage", "run", *tests], test_env),
            (["-m", "coverage", "report"], None),
        ],
    }
    for name in checks:
        for command, env in commands[name]:
            result = subprocess.run([sys.executable, *command], env=env, check=False)
            if result.returncode:
                return result.returncode
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checks", nargs="+", choices=("lint", "typecheck", "test", "coverage"))
    sys.exit(run_checks(parser.parse_args().checks))
