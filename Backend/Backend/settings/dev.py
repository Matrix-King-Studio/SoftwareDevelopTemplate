from .base import *  # noqa: F403

# 开发环境允许开启 DEBUG,便于本地查看错误堆栈和调试信息。
DEBUG = True
ENABLE_API_DOCS = env_bool("ENABLE_API_DOCS", True)

# 本地开发默认不经过反向代理,且便于前端本地端口联调默认允许跨域(可由环境变量覆盖)。
REST_FRAMEWORK = {
    **REST_FRAMEWORK,
    "NUM_PROXIES": env_int("DRF_NUM_PROXIES", 0),
}
_dev_cors_legacy = env_bool("CORS_ORIGIN_ALLOW_ALL", True)
CORS_ALLOW_ALL_ORIGINS = env_bool("CORS_ALLOW_ALL_ORIGINS", _dev_cors_legacy)

# 日志配置。开发环境默认 DEBUG,记录所有成功请求。
DJANGO_LOG_LEVEL = env_str("DJANGO_LOG_LEVEL", "DEBUG")
REQUEST_LOG_LEVEL = env_str("REQUEST_LOG_LEVEL", DJANGO_LOG_LEVEL)
REQUEST_LOG_SUCCESS_MIN_DURATION_MS = env_int("REQUEST_LOG_SUCCESS_MIN_DURATION_MS", 0)
LOGGING = build_logging_config(
    level=DJANGO_LOG_LEVEL,
    request_level=REQUEST_LOG_LEVEL,
    db_level=DJANGO_DB_LOG_LEVEL,
    log_format=DJANGO_LOG_FORMAT,
)

# ── MySQL: 环境变量优先,缺省时使用开发默认值 ──
# 部署/本地可通过系统环境变量或 Backend/.env.dev 覆盖这些值。
MYSQL_HOST = env_str("MYSQL_HOST", "127.0.0.1")
MYSQL_PORT = env_str("MYSQL_PORT", "3306")
MYSQL_NAME = env_str("MYSQL_NAME", "apptemplate_dev")
MYSQL_USER = env_str("MYSQL_USER", "CHANGE_ME")
MYSQL_PASSWORD = env_str("MYSQL_PASSWORD", "CHANGE_ME")
# 开发服务器为每个请求新建线程,连接复用无效,保持默认 conn_max_age=0。
DATABASES = build_mysql_config(
    name=MYSQL_NAME,
    host=MYSQL_HOST,
    port=MYSQL_PORT,
    user=MYSQL_USER,
    password=MYSQL_PASSWORD,
    connect_timeout=env_int("MYSQL_CONNECT_TIMEOUT", 5),
)

# ── Redis: 统一由 base.build_redis_cache_config 封装 ──
# 开发环境默认使用 REDIS_DB=2,避免和 test/prod 默认库冲突。
REDIS_HOST = env_str("REDIS_HOST", "127.0.0.1")
REDIS_PORT = env_int("REDIS_PORT", 6379)
REDIS_DB = env_int("REDIS_DB", 2)
REDIS_PASSWORD = env_str("REDIS_PASSWORD", "")
REDIS_KEY_PREFIX = env_str("REDIS_KEY_PREFIX", "apptemplate-dev")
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

# ── Celery: 默认使用独立 Redis DB(3),避免与缓存库混用 ──
CELERY_REDIS_DB = env_int("CELERY_REDIS_DB", 3)
CELERY_BROKER_URL = env_str(
    "CELERY_BROKER_URL",
    build_redis_url(host=REDIS_HOST, port=REDIS_PORT, db=CELERY_REDIS_DB, password=REDIS_PASSWORD),
)
CELERY_RESULT_BACKEND = env_str("CELERY_RESULT_BACKEND", CELERY_BROKER_URL)
EMAIL_BACKEND = env_str("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
