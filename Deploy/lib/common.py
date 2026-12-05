import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


class DeployError(RuntimeError):
    pass


def parse_env(text, *, strip_quotes=True):
    """Parse literal dotenv text without executing or expanding shell expressions."""
    result = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:]
        if "=" not in line:
            raise DeployError(f"Invalid env assignment on line {number}")
        key, value = line.split("=", 1)
        key = key.strip()
        if not ENV_KEY.fullmatch(key):
            raise DeployError(f"Invalid env key on line {number}")
        value = value.strip()
        if strip_quotes and value[:1] in ("'", '"'):
            if len(value) < 2 or value[-1] != value[0]:
                raise DeployError(f"Unclosed env value on line {number}")
            value = value[1:-1]
        result[key] = value
    return result


def read_env(path, *, strip_quotes=True):
    path = Path(path)
    if not path.exists():
        return {}
    return parse_env(path.read_text(), strip_quotes=strip_quotes)


def env_value(value, *, raw=False):
    """Format one value so that parse_env (or Compose raw env_file) reads it back unchanged."""
    if any(character in value for character in ("\r", "\n", "\x00")):
        raise DeployError("Configuration values cannot contain line breaks")
    if raw:
        # Compose raw files keep quotes literally but cannot express surrounding spaces.
        if value != value.strip():
            raise DeployError("Backend env values cannot start or end with spaces")
        return value
    if value != value.strip() or value[:1] in ("'", '"'):
        return f"'{value}'"
    return value


def render_env(sections, *, header=(), raw=False):
    """Render [(comment, [(key, value), ...]), ...] as a commented env file."""
    lines = [f"# {line}" for line in header]
    for comment, items in sections:
        if not items:
            continue
        if lines:
            lines.append("")
        if comment:
            lines.append(f"# {comment}")
        for key, value in items:
            if not ENV_KEY.fullmatch(key):
                raise DeployError(f"Invalid env key: {key}")
            lines.append(f"{key}={env_value(value, raw=raw)}")
    return "\n".join(lines) + "\n"


def local_path(value):
    """Resolve a local file setting; relative paths are relative to the repository root."""
    path = Path(value).expanduser()
    return path if path.is_absolute() else ROOT / path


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


from urllib.parse import quote


def redact(text, secrets):
    candidates = set()
    for raw in secrets:
        if not raw:
            continue
        value = str(raw)
        candidates.add(value)
        encoded = quote(value, safe="")
        if encoded and encoded != value:
            candidates.add(encoded)
    for value in sorted(candidates, key=len, reverse=True):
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
