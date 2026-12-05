from .base import *

# 生产环境必须关闭 DEBUG,避免向用户暴露错误堆栈、settings 和环境信息。
DEBUG = False
# 生产环境 WSGI 入口,由共享 backend-entrypoint.sh 使用。
WSGI_APPLICATION = "Backend.wsgi_prod.application"

# 缺少 SECRET_KEY / JWT_SECRET_KEY 或仍是仓库开发密钥时拒绝启动。
ensure_deploy_secrets(SECRET_KEY, JWT_SECRET_KEY)

# 日志配置。生产环境默认 INFO,成功请求只记录慢请求,4xx/5xx 始终记录。
DJANGO_LOG_LEVEL = env_str("DJANGO_LOG_LEVEL", "INFO")
REQUEST_LOG_LEVEL = env_str("REQUEST_LOG_LEVEL", DJANGO_LOG_LEVEL)
REQUEST_LOG_SUCCESS_MIN_DURATION_MS = env_int("REQUEST_LOG_SUCCESS_MIN_DURATION_MS", 1000)
LOGGING = build_logging_config(
    level=DJANGO_LOG_LEVEL,
    request_level=REQUEST_LOG_LEVEL,
    db_level=DJANGO_DB_LOG_LEVEL,
)

# ── MySQL: 环境变量优先,缺省时使用生产默认值 ──
# 部署通过服务器 backend.env 和可选 Compose 覆盖文件传入。
MYSQL_HOST = env_str("MYSQL_HOST", "CHANGE_ME")
MYSQL_PORT = env_str("MYSQL_PORT", "3306")
MYSQL_NAME = env_str("MYSQL_NAME", "langcoglab_prod")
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
REDIS_KEY_PREFIX = env_str("REDIS_KEY_PREFIX", "langcoglab-prod")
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

# ── HTTPS:生产环境全站 HTTPS,TLS 在 nginx 终止 ──
# nginx 用 X-Forwarded-Proto 传递原始协议,Django 据此判断请求是否为 HTTPS
# (影响 request.is_secure()、CSRF 来源校验和生成的绝对地址)。
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
# 后台登录的 session Cookie 与 CSRF Cookie 只通过 HTTPS 发送。
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
# HTTP→HTTPS 跳转由 nginx 负责。不启用 SECURE_SSL_REDIRECT:容器内就绪检查走 http,会被重定向而失败。
