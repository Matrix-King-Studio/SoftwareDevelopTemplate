from .base import *  # noqa: F403

# 测试环境默认关闭 DEBUG,防止公网测试部署通过错误页泄露环境变量与密钥;
# 仅在内网临时排查时可通过 DJANGO_DEBUG=true 显式开启。
DEBUG = env_bool("DJANGO_DEBUG", False)

# 缺少 SECRET_KEY / JWT_SECRET_KEY 或仍是占位符/弱密钥时拒绝启动。
ensure_deploy_secrets(SECRET_KEY, JWT_SECRET_KEY)

# 日志配置。测试环境默认 INFO,记录所有成功请求。
DJANGO_LOG_LEVEL = env_str("DJANGO_LOG_LEVEL", "INFO")
REQUEST_LOG_LEVEL = env_str("REQUEST_LOG_LEVEL", DJANGO_LOG_LEVEL)
REQUEST_LOG_SUCCESS_MIN_DURATION_MS = env_int("REQUEST_LOG_SUCCESS_MIN_DURATION_MS", 0)
LOGGING = build_logging_config(
    level=DJANGO_LOG_LEVEL,
    request_level=REQUEST_LOG_LEVEL,
    db_level=DJANGO_DB_LOG_LEVEL,
    log_format=DJANGO_LOG_FORMAT,
)

# ── MySQL: 环境变量优先,缺省时使用测试默认值 ──
# 部署通过服务器 backend.env 和可选 Compose 覆盖文件传入。
MYSQL_HOST = env_str("MYSQL_HOST", "CHANGE_ME")
MYSQL_PORT = env_str("MYSQL_PORT", "3306")
MYSQL_NAME = env_str("MYSQL_NAME", "apptemplate_test")
MYSQL_USER = env_str("MYSQL_USER", "CHANGE_ME")
MYSQL_PASSWORD = env_str("MYSQL_PASSWORD", "CHANGE_ME")
DATABASES = build_mysql_config(
    name=MYSQL_NAME,
    host=MYSQL_HOST,
    port=MYSQL_PORT,
    user=MYSQL_USER,
    password=MYSQL_PASSWORD,
    connect_timeout=env_int("MYSQL_CONNECT_TIMEOUT", 5),
    conn_max_age=env_int("MYSQL_CONN_MAX_AGE", 60),
)

# ── Redis: 统一由 base.build_redis_cache_config 封装 ──
# 测试环境默认使用 REDIS_DB=1,避免和生产默认 DB=0 冲突。
REDIS_HOST = env_str("REDIS_HOST", "CHANGE_ME")
REDIS_PORT = env_int("REDIS_PORT", 6379)
REDIS_DB = env_int("REDIS_DB", 1)
REDIS_PASSWORD = env_str("REDIS_PASSWORD", "")
REDIS_KEY_PREFIX = env_str("REDIS_KEY_PREFIX", "apptemplate-test")
CACHES = build_redis_cache_config(
    host=REDIS_HOST,
    port=REDIS_PORT,
    db=REDIS_DB,
    password=REDIS_PASSWORD,
    key_prefix=REDIS_KEY_PREFIX,
    timeout=env_int("REDIS_CACHE_TIMEOUT", 300),
    socket_connect_timeout=env_int("REDIS_SOCKET_CONNECT_TIMEOUT", 5),
    socket_timeout=env_int("REDIS_SOCKET_TIMEOUT", 5),
)

ALERT_ENV_NAME = env_str("ALERT_ENV_NAME", "test")
CELERY_REDIS_DB = env_int("CELERY_REDIS_DB", 4)
CELERY_RESULT_REDIS_DB = env_int("CELERY_RESULT_REDIS_DB", 7)
CELERY_BROKER_URL = env_str(
    "CELERY_BROKER_URL",
    build_redis_url(host=REDIS_HOST, port=REDIS_PORT, db=CELERY_REDIS_DB, password=REDIS_PASSWORD),
)
CELERY_RESULT_BACKEND = env_str(
    "CELERY_RESULT_BACKEND",
    build_redis_url(
        host=REDIS_HOST, port=REDIS_PORT, db=CELERY_RESULT_REDIS_DB, password=REDIS_PASSWORD
    ),
)
