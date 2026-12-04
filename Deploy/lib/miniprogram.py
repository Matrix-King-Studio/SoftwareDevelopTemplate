"""WeChat mini program (uni-app Vue 3 + TypeScript) build and upload with miniprogram-ci.

The project is expected to follow ``npx degit dcloudio/uni-preset-vue#vite-ts``:
``npm run build:mp-weixin`` writes ``dist/build/mp-weixin``. The API address is passed
as ``VITE_API_BASE_URL`` (read it with ``import.meta.env.VITE_API_BASE_URL``).
miniprogram-ci uploads a development version; 体验版、提交审核和发布 remain manual
steps in the WeChat MP admin console.
"""

import json
import os
import re
from pathlib import Path

from .common import ROOT, DeployError, atomic_write, local_path, run
from .plugins import Plugin
from .transport import require_tools
from .validate import url_host, url_origin, validate_bool, validate_url

MINIPROGRAM_CI = "miniprogram-ci@2.1.31"
VERSION = re.compile(r"[0-9]+(\.[0-9]+){1,3}([-+][0-9A-Za-z.-]+)?\Z")
APPID = re.compile(r"wx[0-9a-f]{16}\Z")
PROJECT_DIR = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*\Z")


def check_appid(value):
    if not APPID.fullmatch(value):
        raise DeployError("AppID 格式应为 wx 加 16 位十六进制字符")
    return value


def check_robot(value):
    if not value.isdigit() or not 1 <= int(value) <= 30:
        raise DeployError("机器人编号必须是 1 到 30")
    return value


def check_project_dir(value):
    if not PROJECT_DIR.fullmatch(value) or ".." in Path(value).parts:
        raise DeployError("请填写仓库内的相对目录，例如 MiniProgram")
    return value.rstrip("/")


class MiniProgram(Plugin):
    name = "miniprogram"
    module = "miniprogram"
    title = "微信小程序（uni-app）"
    files = (
        "Deploy/lib/miniprogram.py",
        ".github/workflows/MiniProgram.yml",
        "Deploy/tests/test_miniprogram.py",
    )
    defaults = {
        "MP_ENABLED": "false",
        "MP_PROJECT_DIR": "MiniProgram",
        "MP_APPID": "",
        "MP_ROBOT": "",
        "MP_API_BASE_URL": "",
        "MP_BUILD_MODE": "",
    }
    local_keys = ("MP_PRIVATE_KEY_FILE",)

    def validate(self, config):
        values = config.values
        values["MP_ENABLED"] = validate_bool(values["MP_ENABLED"], "MP_ENABLED")
        if values["MP_ENABLED"] != "true":
            return
        test = config.environment == "test"
        values["MP_ROBOT"] = values["MP_ROBOT"] or ("2" if test else "1")
        values["MP_BUILD_MODE"] = values["MP_BUILD_MODE"] or ("test" if test else "production")
        try:
            check_appid(values["MP_APPID"])
            check_robot(values["MP_ROBOT"])
            check_project_dir(values["MP_PROJECT_DIR"])
        except DeployError as exc:
            raise DeployError(f"Invalid mini program settings: {exc}") from None
        if not values["MP_API_BASE_URL"]:
            raise DeployError("Set MP_API_BASE_URL for the mini program")
        values["MP_API_BASE_URL"] = validate_url(
            values["MP_API_BASE_URL"], "MP_API_BASE_URL", https=True
        )
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", values["MP_BUILD_MODE"]):
            raise DeployError("Invalid MP_BUILD_MODE")

    def release(self, config, version, desc=None):
        if config["MP_ENABLED"] != "true":
            raise DeployError(
                f"Mini program deployment is disabled for {config.environment} (MP_ENABLED)"
            )
        if not VERSION.fullmatch(version):
            raise DeployError("Mini program version must look like 1.2.3 or 1.2.3-rc.1")
        if not config["MP_PRIVATE_KEY_FILE"]:
            raise DeployError("Set MP_PRIVATE_KEY_FILE to the WeChat code upload key")
        key = local_path(config["MP_PRIVATE_KEY_FILE"])
        if not key.is_file():
            raise DeployError(f"Mini program upload key does not exist: {key}")
        project = ROOT / config["MP_PROJECT_DIR"]
        package = project / "package.json"
        if not package.is_file():
            raise DeployError(f"Create the uni-app project in {config['MP_PROJECT_DIR']} first")
        if "build:mp-weixin" not in json.loads(package.read_text()).get("scripts", {}):
            raise DeployError("The mini program package.json needs a build:mp-weixin script")
        require_tools("npm", "npx", "git")
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("REGISTRY_", "COS_", "OSS_", "MP_"))
        }
        environment.update(
            VITE_API_BASE_URL=config["MP_API_BASE_URL"],
            VITE_APP_ENV=config.environment,
            VITE_APP_VERSION=version,
        )
        print("Installing mini program dependencies...", flush=True)
        install = ["npm", "ci"] if (project / "package-lock.json").is_file() else ["npm", "install"]
        run([*install, "--no-audit", "--no-fund"], cwd=project, env=environment)
        print("Building mp-weixin...", flush=True)
        run(
            ["npm", "run", "build:mp-weixin", "--", "--mode", config["MP_BUILD_MODE"]],
            cwd=project,
            env=environment,
        )
        dist = project / "dist/build/mp-weixin"
        project_config = dist / "project.config.json"
        if not project_config.is_file():
            raise DeployError(f"Build output is missing {project_config.relative_to(ROOT)}")
        # The upload AppID decides the target mini program; keep the build output consistent.
        settings = json.loads(project_config.read_text())
        settings["appid"] = config["MP_APPID"]
        atomic_write(project_config, json.dumps(settings, ensure_ascii=False, indent=2), 0o644)
        if not desc:
            commit = run(["git", "log", "-1", "--format=%h %s"], cwd=ROOT).stdout.strip()
            desc = f"{config.environment} {version} {commit}"
        print(f"Uploading {config['MP_APPID']} {version} with robot {config['MP_ROBOT']}...")
        run(
            [
                "npx",
                "--yes",
                MINIPROGRAM_CI,
                "upload",
                "--pp",
                dist,
                "--pkp",
                key,
                "--appid",
                config["MP_APPID"],
                "--uv",
                version,
                "--ud",
                desc[:200],
                "-r",
                config["MP_ROBOT"],
                "--use-project-config",
            ],
            cwd=project,
            env=environment,
        )
        print(
            "Uploaded as a development version. Set it as 体验版 or submit it for review "
            "in the WeChat MP admin console."
        )

    def ask(self, wizard, values, backend):
        enabled = wizard.confirm(
            "部署微信小程序？（uni-app Vue3+TS 工程，推送标签时上传）",
            values.get("MP_ENABLED") == "true",
        )
        values["MP_ENABLED"] = "true" if enabled else "false"
        if not enabled:
            return
        test = wizard.environment == "test"
        values["MP_PROJECT_DIR"] = wizard.text(
            "小程序工程目录（相对仓库根目录）",
            values.get("MP_PROJECT_DIR") or "MiniProgram",
            validate=check_project_dir,
        )
        values["MP_APPID"] = wizard.text(
            "小程序 AppID", values.get("MP_APPID", ""), validate=check_appid
        )
        values["MP_ROBOT"] = wizard.text(
            "CI 机器人编号 1-30（测试和生产用不同编号，开发版本互不覆盖）",
            values.get("MP_ROBOT") or ("2" if test else "1"),
            validate=check_robot,
        )
        api = values["API_BASE_URL"]
        default = api if api != "/api" else f"{url_origin(values['FRONTEND_URL'])}/api"

        def check_api(value):
            return validate_url(value, "小程序 API 地址", https=True)

        values["MP_API_BASE_URL"] = wizard.text(
            "小程序请求的 API 地址（必须 HTTPS）",
            values.get("MP_API_BASE_URL") or default,
            validate=check_api,
        )
        values["MP_PRIVATE_KEY_FILE"] = wizard.text(
            "代码上传密钥文件（微信公众平台下载的 private.*.key）",
            values.get("MP_PRIVATE_KEY_FILE") or f"Deploy/config/{wizard.environment}.mp.key",
        )
        if not local_path(values["MP_PRIVATE_KEY_FILE"]).is_file():
            wizard.note("密钥文件暂不存在，上传前请放到该路径。")

    def checklist(self, values, environment):
        return [
            f"微信公众平台：把 https://{url_host(values['MP_API_BASE_URL'])} 加入 request 合法域名",
            "微信公众平台：开发管理 → 小程序代码上传，下载上传密钥；GitHub Actions 出口 IP 不固定，"
            "需关闭 IP 白名单或改用固定 IP 的自托管 runner",
            f"推送 mp-{environment}-v<版本号> 标签触发上传，上传后在公众平台设为体验版或提交审核",
        ]


PLUGIN = MiniProgram()
