import json
import os
import subprocess
import tempfile
from pathlib import Path


class DeployError(RuntimeError):
    pass


def read_env(path, *, strip_quotes=True):
    """Read literal dotenv values without executing or expanding shell expressions."""
    result = {}
    if not Path(path).exists():
        return result
    for number, raw in enumerate(Path(path).read_text().splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:]
        if "=" not in line:
            raise DeployError(f"Invalid env assignment on line {number}")
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or not key.replace("_", "").isalnum() or key[0].isdigit():
            raise DeployError(f"Invalid env key on line {number}")
        value = value.strip()
        if strip_quotes and value[:1] in ("'", '"'):
            if len(value) < 2 or value[-1] != value[0]:
                raise DeployError(f"Unclosed env value on line {number}")
            value = value[1:-1]
        result[key] = value
    return result


def atomic_write(path, data, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        os.chmod(temporary, mode)
        stream.write(data.encode() if isinstance(data, str) else data)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def write_json(path, value, mode=0o600):
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n", mode)


def redact(text, secrets):
    for value in sorted({str(v) for v in secrets if v}, key=len, reverse=True):
        text = text.replace(value, "***")
    return text


def run(args, *, cwd=None, env=None, input_text=None, secrets=(), check=True):
    completed = subprocess.run(
        [str(arg) for arg in args],
        cwd=cwd,
        env=env,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
    )
    if check and completed.returncode:
        output = redact(completed.stderr or completed.stdout, secrets)
        # Passwords and tokens are supplied through stdin/environment.
        raise DeployError(f"{Path(str(args[0])).name} failed ({completed.returncode}): {output}")
    return completed
