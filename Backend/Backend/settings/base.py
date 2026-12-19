"""
Django 项目基础配置(所有环境共用)。

环境切分:
- dev.py：本地开发环境,MySQL + Redis,从环境变量或 .env.dev 读取连接信息
- test.py：测试环境,MySQL + Redis,从环境变量或 .env.test 读取连接信息
- prod.py：生产环境,MySQL + Redis,从环境变量或 .env.prod 读取连接信息
- unittest.py：自动化单测环境,内存 SQLite + LocMemCache,不依赖外部服务

认证方案:纯自定义 JWT(Bearer),见 Backend/framework/access/。
统一响应:{code, message, data, requestId},错误附加 error 对象,见 Backend/framework/api/。
"""

import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

from django.core.exceptions import ImproperlyConfigured

# 项目路径:
# - 本文件位于 Backend/Backend/settings/base.py
# - BASE_DIR 指向 Backend/Backend
# - BASE_DIR.parent 指向 Backend,用于 logs/static/media 等项目级目录
BASE_DIR = Path(__file__).resolve().parent.parent

# 添加导包路径(使 apps 下的应用可直接以应用名导入,如 import account)
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "apps"))


def load_env_file():
    """加载当前 settings 对应的环境变量文件。

    例如:
    - ``Backend.settings.dev`` 读取 ``Backend/.env.dev``
    - ``Backend.settings.test`` 读取 ``Backend/.env.test``
    - ``Backend.settings.prod`` 读取 ``Backend/.env.prod``

    优先级:
    1. 系统环境变量 / docker-compose environment 中已经存在的值;
    2. ``.env.<env>`` 文件中的值;
    3. settings 代码里的默认值,例如 ``env_str("MYSQL_HOST", "127.0.0.1")``。

    这里不会覆盖已经存在的系统环境变量,避免部署平台注入的真实配置被本地文件覆盖。
    """
    env_name = os.getenv("DJANGO_SETTINGS_MODULE", "Backend.settings.dev").rsplit(".", 1)[-1]
    env_file = BASE_DIR.parent / f".env.{env_name}"
    if not env_file.exists():
        return

    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'\"")
        if key and key not in os.environ:
            os.environ[key] = value


load_env_file()


def env_str(name, default):
    """读取字符串环境变量;不存在时返回代码默认值。"""
    return os.getenv(name, default)


def env_int(name, default):
    """读取整数环境变量;格式错误时抛出 Django 配置异常,让启动尽早失败。"""
    raw = os.getenv(name, str(default))
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise ImproperlyConfigured(f"{name} must be an integer, got {raw!r}") from exc


def env_bool(name, default):
    """读取布尔环境变量;只接受明确的 true/false 写法,避免误配置被静默吞掉。"""
    raw = os.getenv(name)
    if raw is None:
        return default

    normalized = raw.strip().lower()
    if normalized in ("1", "true", "yes", "on"):
        return True
    if normalized in ("0", "false", "no", "off"):
        return False
    raise ImproperlyConfigured(f"{name} must be a boolean, got {raw!r}")


def env_list(name, default, separator=","):
    """读取逗号分隔的列表环境变量;空字符串会得到空列表。"""
    raw = os.getenv(name)
    if raw is None:
        return default
    return [item.strip() for item in raw.split(separator) if item.strip()]


def build_redis_url(*, host, port, db, password=""):
    """构建标准 Redis 连接串(自动对密码进行 URL 编码)。"""
    redis_auth = f":{quote(str(password), safe='')}@" if password else ""
    return f"redis://{redis_auth}{host}:{port}/{db}"


def build_redis_cache_config(
    *,
    host,
    port,
    db,
    password="",
    key_prefix,
    timeout=300,
    socket_connect_timeout=5,
    socket_timeout=5,
):
    """构建 django-redis 缓存配置。

    dev/test/prod 三个真实环境都使用 Redis 缓存。各环境只负责传入 host/port/db/password
    等参数,Redis URL、连接超时、key 前缀等结构统一在这里生成,避免三份 settings 重复拼接。
    """
    redis_url = build_redis_url(host=host, port=port, db=db, password=password)

    return {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": redis_url,
            "KEY_PREFIX": key_prefix,
            "TIMEOUT": timeout,
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "SOCKET_CONNECT_TIMEOUT": socket_connect_timeout,
                "SOCKET_TIMEOUT": socket_timeout,
            },
        }
    }


def build_mysql_config(
    *,
    name,
    host,
    port,
    user,
    password,
    connect_timeout=5,
    read_timeout=30,
    write_timeout=30,
    conn_max_age=0,
):
    """构建 MySQL 数据库配置;dev/test/prod 只传各自的连接参数。

    - ``conn_max_age``:连接复用秒数。0 表示每个请求结束后关闭连接。Gunicorn 部署建议 60;
      开发服务器为每个请求新建线程,复用无效,保持 0
    - ``CONN_HEALTH_CHECKS``:复用连接前先检测是否可用,避免拿到已被 MySQL 断开的连接
    - 显式配置 ``read_timeout`` / ``write_timeout`` 与严格 ``sql_mode``,防止慢 SQL 无限卡死线程
    """
    return {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": name,
            "HOST": host,
            "PORT": port,
            "USER": user,
            "PASSWORD": password,
            "CONN_MAX_AGE": conn_max_age,
            "CONN_HEALTH_CHECKS": True,
            "OPTIONS": {
                "connect_timeout": connect_timeout,
                "read_timeout": read_timeout,
                "write_timeout": write_timeout,
                "init_command": "SET sql_mode='STRICT_TRANS_TABLES'",
            },
        }
    }


# 仓库内置的开发用密钥:只供 dev 和单测使用。它是公开的,test/prod 由 ensure_deploy_secrets() 拒绝。
_INSECURE_DEV_SECRET_KEY = "django-insecure-$-coch(nitp3%ld7#ffdlqbi5gyy=t9jdq&0fs@w*a=qx1gn!n"
_INSECURE_PLACEHOLDER_SECRETS = frozenset(
    {"change_me", "changeme", "secret", "default", "replace_me"}
)
_MIN_DEPLOY_SECRET_LENGTH = 32
_MIN_DEPLOY_SECRET_UNIQUE_CHARS = 10

# Django 签名密钥。系统环境变量或 .env.<env> 中的 SECRET_KEY 优先。
SECRET_KEY = env_str("SECRET_KEY", _INSECURE_DEV_SECRET_KEY)


def ensure_deploy_secrets(secret_key, jwt_secret_key, *, require_distinct: bool = False):
    """test/prod 加载 settings 时校验签名密钥,缺失、占位符、弱密钥/低熵或开发密钥时拒绝启动。"""
    normalized_values: dict[str, str] = {}
    for name, value in (("SECRET_KEY", secret_key), ("JWT_SECRET_KEY", jwt_secret_key)):
        normalized = value.strip() if isinstance(value, str) else ""
        if (
            not normalized
            or normalized == _INSECURE_DEV_SECRET_KEY
            or normalized.startswith("django-insecure-")
            or normalized.lower() in _INSECURE_PLACEHOLDER_SECRETS
            or len(normalized) < _MIN_DEPLOY_SECRET_LENGTH
            or len(set(normalized)) < _MIN_DEPLOY_SECRET_UNIQUE_CHARS
        ):
            raise ImproperlyConfigured(
                f"{name} 未配置、长度不足 {_MIN_DEPLOY_SECRET_LENGTH} 字符、熵值过低或仍为占位符/开发密钥,"
                "test/prod 环境禁止使用;请在服务器 backend.env 中配置随机生成的强密钥"
            )
        normalized_values[name] = normalized

    if require_distinct and normalized_values["SECRET_KEY"] == normalized_values["JWT_SECRET_KEY"]:
        raise ImproperlyConfigured(
            "生产环境禁止 JWT_SECRET_KEY 与 SECRET_KEY 复用同一密钥;请分别为两者配置独立的强随机密钥"
        )


def ensure_deploy_security(
    *,
    cors_allow_all_origins: bool,
    cors_allow_credentials: bool,
    required_values: dict[str, str] | None = None,
) -> None:
    """生产环境启动安全闸门:禁止全放开 CORS 叠加凭证以及未替换的 CHANGE_ME 连接占位符。"""
    if cors_allow_all_origins and cors_allow_credentials:
        raise ImproperlyConfigured(
            "生产环境禁止同时启用 CORS_ALLOW_ALL_ORIGINS 与 CORS_ALLOW_CREDENTIALS;"
            "请关闭全放开配置并显式填写 CORS_ALLOWED_ORIGINS 白名单"
        )
    if cors_allow_all_origins:
        raise ImproperlyConfigured(
            "生产环境禁止启用 CORS_ALLOW_ALL_ORIGINS;请通过 CORS_ALLOWED_ORIGINS 配置白名单"
        )
    for name, value in (required_values or {}).items():
        normalized = value.strip() if isinstance(value, str) else ""
        if not normalized or normalized.lower() in _INSECURE_PLACEHOLDER_SECRETS:
            raise ImproperlyConfigured(
                f"{name} 未配置或仍为占位符,生产环境禁止使用;请在服务器 backend.env 中配置真实值"
            )


# 允许访问的主机。生产环境应通过 ALLOWED_HOSTS 收紧为域名/IP 白名单。
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", ["localhost", "127.0.0.1"])

# 发布控制器写入的应用版本,用于确认新服务或回滚服务已经就绪。
APP_VERSION = env_str("APP_VERSION", "dev")

# 允许提交受 CSRF 保护的 Django 表单的跨站来源。
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS", ["https://localhost:8000"])

# 应用列表:
# - Django 内置应用提供 admin/auth/session/static 等能力
# - 第三方应用提供 DRF、过滤、跨域和导入导出
# - 自定义业务应用统一放在 Backend/apps 下
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "django_filters",
    "corsheaders",
    # 自定义应用
    "account",
]

# Django 后台使用内置用户。JWT 认证直接读取 account.User。
AUTH_USER_MODEL = "auth.User"

# 中间件链路。顺序会影响请求处理:
# - RequestLogMiddleware 放在首位:后续中间件和视图产生的日志都带 requestId,
#   所有响应(含 CORS 预检、重定向、中间件报错)都带 X-Request-Id;
#   它在响应返回后才读取 request.user,此时认证已完成
# - corsheaders 尽量靠前处理跨域头
# - CsrfViewMiddleware 保护普通 Django 表单。DRF 接口使用 Bearer JWT 鉴权。
MIDDLEWARE = [
    "Backend.framework.logging.middleware.RequestLogMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "Backend.urls"

# Django 模板引擎配置供项目的 Django 视图使用。
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "Backend.wsgi.application"

# 注册和修改密码时执行的校验规则。
# 最小长度默认 8 位,使用中文提示的子类(Django 5.2 该提示缺少中文翻译)。
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "Backend.framework.access.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# 国际化与时区。USE_TZ=True 表示数据库统一以 UTC 存储,
# DRF 序列化输出带时区的 ISO-8601 时间,Django Admin 按 TIME_ZONE(Asia/Shanghai)展示。
LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = True

# 静态文件和媒体文件目录。collectstatic 会收集到 STATIC_ROOT。
STATIC_URL = "static/"
STATIC_ROOT = os.path.join(BASE_DIR.parent, "static")
os.makedirs(STATIC_ROOT, exist_ok=True)
MEDIA_URL = "media/"
MEDIA_ROOT = os.path.join(BASE_DIR.parent, "media")
os.makedirs(MEDIA_ROOT, exist_ok=True)

# 默认主键类型。新模型未显式声明主键时使用 BigAutoField。
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ═══════════════════════════════════════════════════════════════════════════════
# DRF 配置
# ═══════════════════════════════════════════════════════════════════════════════
REST_FRAMEWORK: dict[str, Any] = {
    # 自定义 JWT Bearer 认证(替代默认 Session / Token 认证)
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "Backend.framework.access.authentication.BearerTokenAuthentication",
    ],
    # 默认要求登录,匿名接口用 permission_classes=[AllowAny] 显式开放
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    # 全局异常处理器:统一 {code, message, data, requestId, error} 错误响应
    "EXCEPTION_HANDLER": "Backend.framework.api.exception_handler.custom_exception_handler",
    # OpenAPI 3 Schema 自动生成(drf-spectacular)
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # 只输出 JSON(不提供 DRF 可浏览 API 页面);未包装的响应(通用视图、ViewSet)
    # 由该渲染器补成统一结构
    "DEFAULT_RENDERER_CLASSES": ["Backend.framework.api.renderers.EnvelopeJSONRenderer"],
    # 统一分页
    "DEFAULT_PAGINATION_CLASS": "Backend.framework.api.pagination.StandardPageNumberPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_FILTER_BACKENDS": ("django_filters.rest_framework.DjangoFilterBackend",),
    # 公开接口限流,配合视图 throttle_scope 使用;匿名请求按客户端 IP 计数。
    # 反向代理层数(如 Nginx -> Gunicorn 为 1;面板 Nginx -> 前端容器 Nginx -> Gunicorn 为 2)。
    # 设置 NUM_PROXIES 后 DRF 只信任 X-Forwarded-For 最右侧第 N 跳,防止客户端伪造请求头绕过限流。
    "NUM_PROXIES": env_int("DRF_NUM_PROXIES", 1),
    "DEFAULT_THROTTLE_RATES": {
        "login": "10/min",
        "register": "5/min",
        "token_refresh": "20/min",
        "password_change": "5/min",
        "password_reset": "5/min",
    },
}

# ═══════════════════════════════════════════════════════════════════════════════
# OpenAPI 3 / Swagger 文档(drf-spectacular)
# ═══════════════════════════════════════════════════════════════════════════════
# 默认仅开发环境(DEBUG=True)暴露文档路由;测试/生产按需通过 ENABLE_API_DOCS=true 开启。
ENABLE_API_DOCS = env_bool("ENABLE_API_DOCS", False)
SPECTACULAR_SETTINGS = {
    "TITLE": "AppTemplate API",
    "DESCRIPTION": (
        "AppTemplate 后端 REST API 契约文档。统一响应为 {code, message, data, requestId}，"
        "错误响应附加 error 对象，业务错误码见 error.code。"
    ),
    "VERSION": APP_VERSION,
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "ApiErrorCode": "Backend.framework.api.error_codes.ERROR_CODE_CHOICES",
    },
}

# 默认测试发现范围:避免直接运行 `python manage.py test` 时误将环境配置模块 Backend/settings/test.py 当作测试用例导入。
TEST_RUNNER = "Backend.test_runner.AppDiscoverRunner"

# ═══════════════════════════════════════════════════════════════════════════════
# JWT 配置(被 Backend/framework/access/token_service.py 读取)
# ═══════════════════════════════════════════════════════════════════════════════
# JWT 签名密钥默认回退到 SECRET_KEY。真实项目建议在环境变量中配置独立密钥。
JWT_SECRET_KEY = env_str("JWT_SECRET_KEY", SECRET_KEY)
# JWT 签名算法。当前 TokenService 使用 HS256 对称签名。
JWT_ALGORITHM = "HS256"
# access token 有效期(分钟),用于普通接口鉴权。
JWT_ACCESS_TOKEN_TTL_MINUTES = env_int("JWT_ACCESS_TOKEN_TTL_MINUTES", 30)
# refresh token 有效期(天),用于刷新 access token。
JWT_REFRESH_TOKEN_TTL_DAYS = env_int("JWT_REFRESH_TOKEN_TTL_DAYS", 7)
# 用户状态缓存秒数(0 表示每次实时查库;生产可按需调大以降低高并发 DB 读压,吊销时主动清缓存)。
JWT_USER_CACHE_TTL_SECONDS = env_int("JWT_USER_CACHE_TTL_SECONDS", 0)
# Refresh Token 合法并发宽限秒数(默认 5 秒,避免多 Tab 或弱网重试触发误判全端互踢;设 0 关闭)。
JWT_REFRESH_GRACE_SECONDS = env_int("JWT_REFRESH_GRACE_SECONDS", 5)
# 单用户最多保留的在线设备会话数,超限时自动淘汰最久未活跃会话。
JWT_MAX_ACTIVE_SESSIONS = env_int("JWT_MAX_ACTIVE_SESSIONS", 20)
# 账号级防爆破锁定:同一用户名连续登录失败达到上限后临时锁定(防分布式代理 IP 撞库)。
AUTH_LOGIN_MAX_FAILURES = env_int("AUTH_LOGIN_MAX_FAILURES", 5)
AUTH_LOGIN_LOCKOUT_SECONDS = env_int("AUTH_LOGIN_LOCKOUT_SECONDS", 900)
# 管理后台路径(生产可通过 ADMIN_URL_PATH 自定义为非默认路径降低扫描面)。
ADMIN_URL_PATH = env_str("ADMIN_URL_PATH", "admin/")
# /health/ 就绪探针结果进程内短缓存秒数,防止公网高频探测打满工作线程。
HEALTH_CACHE_TTL_SECONDS = env_int("HEALTH_CACHE_TTL_SECONDS", 3)

# ═══════════════════════════════════════════════════════════════════════════════
# CORS 跨域
# ═══════════════════════════════════════════════════════════════════════════════
# 纯 JWT Bearer 架构默认关闭 Cookie 凭证透传,缩小 /admin/ Django Session 的跨站暴露面。
CORS_ALLOW_CREDENTIALS = env_bool("CORS_ALLOW_CREDENTIALS", False)
# django-cors-headers 4.x 标准名 CORS_ALLOW_ALL_ORIGINS;默认关闭(安全优先),
# 兼容旧环境变量名 CORS_ORIGIN_ALLOW_ALL(新名优先)。dev 环境按需放开,prod 禁止开启。
_cors_allow_all_default = env_bool("CORS_ORIGIN_ALLOW_ALL", False)
CORS_ALLOW_ALL_ORIGINS = env_bool("CORS_ALLOW_ALL_ORIGINS", _cors_allow_all_default)
# CORS_ALLOWED_ORIGINS 用于生产白名单,多个来源用英文逗号分隔。
CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", [])
CORS_ALLOW_METHODS = ("GET", "OPTIONS", "PATCH", "DELETE", "POST", "PUT")
CORS_ALLOW_HEADERS = (
    "XMLHttpRequest",
    "X_FILENAME",
    "accept-encoding",
    "authorization",
    "content-type",
    "dnt",
    "idempotency-key",
    "origin",
    "user-agent",
    "x-csrftoken",
    "x-request-id",
    "x-requested-with",
    "x-trace-id",
    "Pragma",
)
# 允许跨域部署时前端 JS 读取响应头 X-Request-Id(同域部署无需此项)。
CORS_EXPOSE_HEADERS = ["X-Request-Id"]

# ═══════════════════════════════════════════════════════════════════════════════
# 日志
# ═══════════════════════════════════════════════════════════════════════════════
# 日志目录固定在 Backend/logs。Compose 把 DEPLOY_ROOT/shared/logs 挂载到该目录。
LOG_DIR = os.path.join(BASE_DIR.parent, "logs")
os.makedirs(LOG_DIR, exist_ok=True)
# 单个日志文件最大大小,默认 300MB。
DJANGO_LOG_MAX_BYTES = env_int("DJANGO_LOG_MAX_BYTES", 300 * 1024 * 1024)
# 日志轮转保留文件数量,默认保留 10 个历史文件。
DJANGO_LOG_BACKUP_COUNT = env_int("DJANGO_LOG_BACKUP_COUNT", 10)


def build_logging_config(*, level, request_level=None, db_level="INFO", log_format="text"):
    """构建 LOGGING 配置;dev/test/prod 按各自默认值调用,unittest 另行静默。

    支持 ``log_format="text"``(人工易读)与 ``log_format="json"``(单行 JSON,
    便于 ELK/Loki/SLS 聚合分析与告警;生产环境默认 json)。
    """
    level = level.upper()
    request_level = (request_level or level).upper()
    use_json = str(log_format).strip().lower() == "json"
    file_formatter = "json" if use_json else "verbose"
    console_formatter = "json" if use_json else "simple"

    def rotating_file(filename, handler_level):
        return {
            "level": handler_level,
            "class": "concurrent_log_handler.ConcurrentRotatingFileHandler",
            "filename": os.path.join(LOG_DIR, filename),
            "maxBytes": DJANGO_LOG_MAX_BYTES,
            "backupCount": DJANGO_LOG_BACKUP_COUNT,
            "encoding": "utf-8",
            "formatter": file_formatter,
            "filters": ["request_id"],
        }

    handlers = {
        "console": {
            "level": "DEBUG",
            "class": "logging.StreamHandler",
            "formatter": console_formatter,
            "filters": ["request_id"],
        },
        "file": rotating_file("django.log", "DEBUG"),
        "error_file": rotating_file("error.log", "ERROR"),
    }

    return {
        "version": 1,
        "disable_existing_loggers": False,
        # 为每条日志注入 request_id(与响应体 requestId / 响应头 X-Request-Id 一致)
        "filters": {"request_id": {"()": "Backend.framework.logging.request_id.RequestIDFilter"}},
        "formatters": {
            "verbose": {
                "format": "%(asctime)s %(levelname)s %(process)d [rid:%(request_id)s] "
                "%(name)s:%(lineno)d %(message)s"
            },
            "simple": {
                "format": "%(asctime)s %(levelname)s [rid:%(request_id)s] %(name)s %(message)s"
            },
            "json": {
                "()": "Backend.framework.logging.formatters.JsonLogFormatter",
            },
        },
        "handlers": handlers,
        "root": {"handlers": list(handlers), "level": level},
        "loggers": {
            # 去掉 Django 默认挂在 django logger 上的 console/mail_admins,统一交给 root 输出
            "django": {"handlers": [], "level": level, "propagate": True},
            # 请求摘要日志,见 Backend/framework/logging/middleware.py
            "request": {"level": request_level},
            # 账号安全审计日志(登录/登出/改密/重置/踢设备),不受慢请求阈值过滤
            "security.audit": {"level": "INFO"},
            "django.db.backends": {"level": db_level.upper()},
            # runserver 启动时逐个记录被监视的文件、模板变量解析失败,DEBUG 级别会刷屏
            "django.utils.autoreload": {"level": "INFO"},
            "django.template": {"level": "INFO"},
        },
    }


# Django 通用日志级别。dev/test/prod 可通过 .env 或 compose environment 覆盖。
DJANGO_LOG_LEVEL = env_str("DJANGO_LOG_LEVEL", "INFO")
# 日志输出格式:text 或 json(prod 默认 json,dev/test 默认 text)。
DJANGO_LOG_FORMAT = env_str("DJANGO_LOG_FORMAT", "text")
# 请求日志 logger 的级别;默认跟随 DJANGO_LOG_LEVEL。
REQUEST_LOG_LEVEL = env_str("REQUEST_LOG_LEVEL", DJANGO_LOG_LEVEL)
# 成功请求日志的最小耗时阈值(毫秒):0=记录全部成功请求。4xx/5xx 始终记录。
REQUEST_LOG_SUCCESS_MIN_DURATION_MS = env_int("REQUEST_LOG_SUCCESS_MIN_DURATION_MS", 0)
# SQL 日志级别。默认 INFO 不输出 SQL;本地排查时设为 DEBUG。
DJANGO_DB_LOG_LEVEL = env_str("DJANGO_DB_LOG_LEVEL", "INFO")
# Prometheus /metrics/ 采集令牌(可选;留空时仅允许环回地址访问)及多进程聚合目录。
METRICS_TOKEN = env_str("METRICS_TOKEN", "")
METRICS_MULTIPROC_DIR = env_str("METRICS_MULTIPROC_DIR", "")

# ═══════════════════════════════════════════════════════════════════════════════
# 告警通知(钉钉 / 飞书 Webhook,5xx 异常自动去重推送,留空则静默关闭)
# ═══════════════════════════════════════════════════════════════════════════════
ALERT_ENV_NAME = env_str("ALERT_ENV_NAME", "dev")
ALERT_DINGTALK_WEBHOOK = env_str("ALERT_DINGTALK_WEBHOOK", "")
ALERT_DINGTALK_SECRET = env_str("ALERT_DINGTALK_SECRET", "")
ALERT_FEISHU_WEBHOOK = env_str("ALERT_FEISHU_WEBHOOK", "")
ALERT_FEISHU_SECRET = env_str("ALERT_FEISHU_SECRET", "")
ALERT_COOLDOWN_SECONDS = env_int("ALERT_COOLDOWN_SECONDS", 60)
ALERT_WEBHOOK_TIMEOUT_SECONDS = env_int("ALERT_WEBHOOK_TIMEOUT_SECONDS", 3)

# ═══════════════════════════════════════════════════════════════════════════════
# 密码重置令牌与邮件发送配置(Redis 存储一次性重置码 + SMTP 环境变量)
# ═══════════════════════════════════════════════════════════════════════════════
PASSWORD_RESET_TOKEN_TTL_SECONDS = env_int("PASSWORD_RESET_TOKEN_TTL_SECONDS", 900)
DEFAULT_FROM_EMAIL = env_str("DEFAULT_FROM_EMAIL", "noreply@example.com")
EMAIL_BACKEND = env_str("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = env_str("EMAIL_HOST", "localhost")
EMAIL_PORT = env_int("EMAIL_PORT", 587)
EMAIL_HOST_USER = env_str("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env_str("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
EMAIL_TIMEOUT = env_int("EMAIL_TIMEOUT", 10)

# ═══════════════════════════════════════════════════════════════════════════════
# Celery 异步任务与定时任务默认配置(独立 Worker / Beat 容器)
# ═══════════════════════════════════════════════════════════════════════════════
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_ENABLE_UTC = True
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_TASK_IGNORE_RESULT = env_bool("CELERY_TASK_IGNORE_RESULT", True)
CELERY_RESULT_EXPIRES = env_int("CELERY_RESULT_EXPIRES", 3600)
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "visibility_timeout": env_int("CELERY_VISIBILITY_TIMEOUT", 3600),
    "socket_connect_timeout": env_int("REDIS_SOCKET_CONNECT_TIMEOUT", 5),
    "socket_timeout": env_int("REDIS_SOCKET_TIMEOUT", 5),
}
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_SOFT_TIME_LIMIT = env_int("CELERY_TASK_SOFT_TIME_LIMIT", 300)
CELERY_TASK_TIME_LIMIT = env_int("CELERY_TASK_TIME_LIMIT", 360)
CELERY_TASK_DEFAULT_QUEUE = env_str("CELERY_TASK_DEFAULT_QUEUE", "default")
CELERY_BEAT_SCHEDULE: dict[str, Any] = {}

LOGGING = build_logging_config(
    level=DJANGO_LOG_LEVEL,
    request_level=REQUEST_LOG_LEVEL,
    db_level=DJANGO_DB_LOG_LEVEL,
    log_format=DJANGO_LOG_FORMAT,
)
