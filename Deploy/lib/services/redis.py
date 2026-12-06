"""Docker Redis deployed in the backend's Compose project; data stays in a named volume."""

import secrets

from ..common import DeployError, atomic_write
from ..plugins import DockerService
from ..validate import validate_repository


class RedisService(DockerService):
    name = "redis"
    module = "redis-docker"
    title = "Docker（与后端同一 Compose 网络，开启 AOF 持久化）"
    files = ("Deploy/lib/services/redis.py", "Deploy/compose.redis.yml")
    defaults = {"REDIS_IMAGE": "redis:7.4-alpine"}
    mode_key = "REDIS_MODE"
    compose_file = "compose.redis.yml"

    def validate(self, config):
        if config[self.mode_key] == "docker":
            validate_repository(config["REDIS_IMAGE"], "REDIS_IMAGE")

    def prepare(self, deployer, config, private):
        # The password is written to a 0600 file instead of the Redis command line.
        password = private.get("REDIS_PASSWORD", "")
        if any(character in password for character in ("\n", "\r", "\x00")):
            raise DeployError("Redis password contains an unsupported control character")
        escaped = password.replace("\\", "\\\\").replace('"', '\\"')
        # 配置 maxmemory(留足余量低于容器 512m 上限防 OOM Killer 强杀)与 noeviction(保护 JWT 吊销表与 Celery 队列绝不被随机淘汰)
        redis_config = (
            "bind 0.0.0.0\n"
            "protected-mode yes\n"
            "dir /data\n"
            "appendonly yes\n"
            "maxmemory 384mb\n"
            "maxmemory-policy noeviction\n"
        )
        if password:
            redis_config += f'requirepass "{escaped}"\n'
        atomic_write(deployer.root / "redis.conf", redis_config)
        # 仅向 Redis 容器暴露健康检查所需的 REDIS_PASSWORD，避免泄露应用全量密钥
        atomic_write(deployer.root / "redis.env", f"REDIS_PASSWORD={password}\n")

    def ask(self, wizard, values, backend):
        backend["REDIS_HOST"] = "redis"
        backend["REDIS_PORT"] = "6379"
        backend["REDIS_DB"] = backend.get("REDIS_DB") or "0"
        backend["REDIS_PASSWORD"] = wizard.secret(
            "Redis 密码（回车自动生成）",
            backend.get("REDIS_PASSWORD", ""),
            generate=lambda: secrets.token_urlsafe(24),
        )
        values["REDIS_IMAGE"] = values.get("REDIS_IMAGE") or self.defaults["REDIS_IMAGE"]


PLUGIN = RedisService()
