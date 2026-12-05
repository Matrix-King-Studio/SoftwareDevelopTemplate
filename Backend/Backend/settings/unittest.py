"""
自动化测试专用 Django settings。

用途:
1. 供 ``make test`` 和 ``make coverage`` 使用。
2. 与 dev / test / prod 三套真实环境的数据库、缓存完全隔离;
3. 使用内存 SQLite + 本地内存缓存,不连接任何 MySQL / Redis 实例,
   即使本机未启动数据库/缓存服务也能跑单测。
"""

from .base import *  # noqa: F403

DEBUG = True

# ── 内存 SQLite:测试结束即销毁,不落任何文件,不碰 MySQL ──
# 单元测试只验证业务逻辑和 API 行为,不依赖外部数据库服务。
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

# ── 本地进程内存缓存:不依赖 Redis ──
# 避免单测环境因为 Redis 未启动而失败。
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "unittest-default",
    }
}

# ── 放宽限流:所有用例都以 127.0.0.1 访问,本地内存缓存在用例之间不清空,按真实速率
#    会让后面的注册/登录用例被 429 拦截。限流行为由专门的用例临时调低速率验证。──
REST_FRAMEWORK = {
    **REST_FRAMEWORK,
    "NUM_PROXIES": env_int("DRF_NUM_PROXIES", 1),
    "DEFAULT_THROTTLE_RATES": dict.fromkeys(REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"], "1000/min"),
}

# ── 加速密码哈希:单测中大量建用户时显著提速(仅测试环境可用此弱哈希) ──
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

# ── 邮件走内存后端,不真正发信 ──
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
# ── 单测默认关闭 /health/ 进程内短缓存,避免用例间相互串扰(专门的缓存用例通过 override_settings 测试) ──
HEALTH_CACHE_TTL_SECONDS = 0

# ── Celery 单测模式:内存同步执行,不依赖外部 Redis / Worker ──
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_BROKER_URL = "memory://"
CELERY_RESULT_BACKEND = "cache+memory://"

# ── 静默日志:避免测试输出被请求日志/错误日志刷屏 ──
# 覆盖 base.py 的 LOGGING(不加载 RequestIDFilter),仅保留 CRITICAL 级别。
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "level": "CRITICAL",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "CRITICAL",
    },
}
