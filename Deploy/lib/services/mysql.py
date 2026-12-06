"""Docker MySQL deployed in the backend's Compose project; data stays in a named volume."""

import secrets

from ..common import DeployError, atomic_write
from ..plugins import DockerService
from ..validate import validate_repository


class MysqlService(DockerService):
    name = "mysql"
    module = "mysql-docker"
    title = "Docker（与后端同一 Compose 网络，数据保存在命名卷）"
    files = ("Deploy/lib/services/mysql.py", "Deploy/compose.mysql.yml")
    defaults = {"MYSQL_IMAGE": "mysql:8.4"}
    mode_key = "MYSQL_MODE"
    compose_file = "compose.mysql.yml"

    def validate(self, config):
        if config[self.mode_key] == "docker":
            validate_repository(config["MYSQL_IMAGE"], "MYSQL_IMAGE")

    def prepare(self, deployer, config, private):
        keys = ("MYSQL_NAME", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_ROOT_PASSWORD")
        lines = []
        for key in keys:
            value = private.get(key)
            if not value:
                raise DeployError(f"Docker MySQL requires {key} in backend.env")
            if any(ch in value for ch in ("\n", "\r", "\x00")):
                raise DeployError(f"{key} contains an unsupported control character")
            lines.append(f"{key}={value}")
        # 生成仅含 MySQL 凭据的 0600 独立 env 文件，隔离应用 SECRET_KEY/JWT_SECRET_KEY
        atomic_write(deployer.root / "mysql.env", "\n".join(lines) + "\n")

    def ask(self, wizard, values, backend):
        # The Compose override points the backend at mysql:3306 on the project network.
        backend["MYSQL_HOST"] = "mysql"
        backend["MYSQL_PORT"] = "3306"
        backend["MYSQL_NAME"] = wizard.text(
            "数据库名", backend.get("MYSQL_NAME") or f"apptemplate_{wizard.environment}"
        )
        backend["MYSQL_USER"] = wizard.text("应用账号", backend.get("MYSQL_USER") or "apptemplate")
        backend["MYSQL_PASSWORD"] = wizard.secret(
            "应用账号密码（回车自动生成）",
            backend.get("MYSQL_PASSWORD", ""),
            generate=lambda: secrets.token_urlsafe(24),
        )
        backend["MYSQL_ROOT_PASSWORD"] = wizard.secret(
            "MySQL root 密码（回车自动生成，仅首次初始化数据卷时生效）",
            backend.get("MYSQL_ROOT_PASSWORD", ""),
            generate=lambda: secrets.token_urlsafe(24),
        )
        values["MYSQL_IMAGE"] = values.get("MYSQL_IMAGE") or self.defaults["MYSQL_IMAGE"]


PLUGIN = MysqlService()
