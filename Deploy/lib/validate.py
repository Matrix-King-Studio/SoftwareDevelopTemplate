import ipaddress
import re
import shlex
from pathlib import Path
from urllib.parse import urlsplit

from .common import DeployError

IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,100}\Z")
REPOSITORY = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9./:_-]*\Z")
UPSTREAM = re.compile(r"[a-zA-Z0-9._-]+:[0-9]{1,5}\Z")


def validate_id(value, name="identifier"):
    if not IDENTIFIER.fullmatch(value) or value in (".", ".."):
        raise DeployError(f"Invalid {name}")
    return value


def validate_url(value, name, *, api=False, https=False):
    if api and value == "/api":
        return value
    parsed = urlsplit(value)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or any(character.isspace() for character in value)
        or "\\" in value
    ):
        raise DeployError(f"Invalid {name}: expected an HTTP(S) URL without credentials/query")
    if https and parsed.scheme != "https":
        raise DeployError(f"{name} must use HTTPS")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise DeployError(f"Invalid {name} port") from exc
    return value.rstrip("/")


def url_host(value):
    return urlsplit(value).hostname or ""


def url_origin(value):
    parsed = urlsplit(value)
    return f"{parsed.scheme}://{parsed.netloc}"


def url_path(value):
    return urlsplit(value).path.rstrip("/")


def validate_path(value, name):
    path = Path(value)
    if (
        not path.is_absolute()
        or ".." in path.parts
        or str(path) in ("/", "/etc", "/usr", "/var")
        or ":" in value
        or any(ord(character) < 32 or character in ";{}\"'" for character in value)
        or any(character.isspace() for character in value)
    ):
        raise DeployError(f"Invalid {name}: expected a dedicated absolute directory")
    return str(path)


def validate_port(value, name):
    try:
        valid = 0 < int(value) < 65536
    except ValueError:
        valid = False
    if not valid:
        raise DeployError(f"{name} must be a valid port")
    return str(int(value))


def validate_positive(value, name):
    if not value.isdigit() or int(value) < 1:
        raise DeployError(f"{name} must be a positive integer")
    return value


def validate_bool(value, name):
    if value.lower() not in ("true", "false"):
        raise DeployError(f"{name} must be true or false")
    return value.lower()


def validate_upstream(value, name):
    if not UPSTREAM.fullmatch(value) or not 0 < int(value.rsplit(":", 1)[1]) < 65536:
        raise DeployError(f"{name} must be host:port without scheme or path")
    return value


def validate_bind(value, name):
    try:
        ipaddress.IPv4Address(value)
    except ValueError as exc:
        raise DeployError(f"{name} must be an IPv4 address such as 127.0.0.1 or 0.0.0.0") from exc
    return value


def validate_repository(value, name):
    if not REPOSITORY.fullmatch(value):
        raise DeployError(f"Invalid {name}")
    return value


def split_command(value, name):
    """Split a configured command without invoking a shell."""
    try:
        parts = shlex.split(value)
    except ValueError as exc:
        raise DeployError(f"Invalid {name}") from exc
    if not parts:
        raise DeployError(f"Set {name}")
    return parts
