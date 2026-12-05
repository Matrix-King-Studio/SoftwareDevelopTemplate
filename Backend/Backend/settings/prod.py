from .base import *

# 生产环境必须关闭 DEBUG,避免向用户暴露错误堆栈、settings 和环境信息。
DEBUG = False

# 缺少 SECRET_KEY / JWT_SECRET_KEY、低熵/占位符/弱密钥,或生产复用同一密钥时拒绝启动。
ensure_deploy_secrets(SECRET_KEY, JWT_SECRET_KEY, require_distinct=True)

# 日志配置。生产环境默认 INFO + JSON 结构化格式,成功请求只记录慢请求,4xx/5xx 始终记录。
DJANGO_LOG_LEVEL = env_str("DJANGO_LOG_LEVEL", "INFO")
DJANGO_LOG_FORMAT = env_str("DJANGO_LOG_FORMAT", "json")
REQUEST_LOG_LEVEL = env_str("REQUEST_LOG_LEVEL", DJANGO_LOG_LEVEL)
REQUEST_LOG_SUCCESS_MIN_DURATION_MS = env_int("REQUEST_LOG_SUCCESS_MIN_DURATION_MS", 1000)
LOGGING = build_logging_config(
    level=DJANGO_LOG_LEVEL,
    request_level=REQUEST_LOG_LEVEL,
    db_level=DJANGO_DB_LOG_LEVEL,
    log_format=DJANGO_LOG_FORMAT,
)

# ── MySQL: 环境变量优先,缺省时使用生产默认值 ──
# 部署通过服务器 backend.env 和可选 Compose 覆盖文件传入。
MYSQL_HOST = env_str("MYSQL_HOST", "CHANGE_ME")
MYSQL_PORT = env_str("MYSQL_PORT", "3306")
MYSQL_NAME = env_str("MYSQL_NAME", "apptemplate_prod")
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
# 生产环境默认使用 REDIS_DB=0。
REDIS_HOST = env_str("REDIS_HOST", "CHANGE_ME")
REDIS_PORT = env_int("REDIS_PORT", 6379)
REDIS_DB = env_int("REDIS_DB", 0)
REDIS_PASSWORD = env_str("REDIS_PASSWORD", "")
REDIS_KEY_PREFIX = env_str("REDIS_KEY_PREFIX", "apptemplate-prod")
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

ALERT_ENV_NAME = env_str("ALERT_ENV_NAME", "prod")
CELERY_REDIS_DB = env_int("CELERY_REDIS_DB", 5)
CELERY_RESULT_REDIS_DB = env_int("CELERY_RESULT_REDIS_DB", 6)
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

# 生产启动安全闸门:禁止全放开 CORS,并拦截未替换的数据库/缓存占位符。
ensure_deploy_security(
    cors_allow_all_origins=CORS_ALLOW_ALL_ORIGINS,
    cors_allow_credentials=CORS_ALLOW_CREDENTIALS,
    required_values={
        "MYSQL_HOST": MYSQL_HOST,
        "MYSQL_USER": MYSQL_USER,
        "MYSQL_PASSWORD": MYSQL_PASSWORD,
        "REDIS_HOST": REDIS_HOST,
    },
)

# ── HTTPS 与浏览器安全头:生产环境全站 HTTPS,TLS 在 nginx 终止 ──
# nginx 用 X-Forwarded-Proto 传递原始协议,Django 据此判断请求是否为 HTTPS
# (影响 request.is_secure()、CSRF 来源校验和生成的绝对地址)。
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
# 会话和 CSRF Cookie 只通过 HTTPS 发送,并收紧 SameSite 与 HttpOnly。
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_SAMESITE = "Lax"
# HSTS 与内容类型嗅探防护。
SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", 31536000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", True)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
# HTTP→HTTPS 跳转由 nginx 负责。不启用 SECURE_SSL_REDIRECT:容器内就绪检查走 http,会被重定向而失败。
