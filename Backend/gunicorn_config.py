import os
from contextlib import suppress
from pathlib import Path


def load_env_file():
    """在 Gunicorn 读取配置前加载对应环境变量文件。

    Django settings 会在导入 ``Backend.settings.test/prod`` 时加载 ``.env.test`` 或
    ``.env.prod``。但 Gunicorn 会先读取本文件,此时 Django settings 尚未执行,因此这里
    需要独立加载一次环境变量文件,确保 ``GUNICORN_WORKERS`` / ``GUNICORN_THREADS`` 等
    Gunicorn 自身参数也能从环境变量文件生效。

    优先级:
    1. 系统环境变量或 docker-compose ``environment`` 中显式传入的值;
    2. ``Backend/.env.test`` 或 ``Backend/.env.prod`` 中的值;
    3. 本文件里的代码默认值。

    本函数不会覆盖已经存在的系统环境变量,避免部署平台注入的真实配置被本地文件覆盖。
    """
    env_name = os.getenv("GUNICORN_ENV_NAME", "prod")
    env_file = Path(__file__).resolve().parent / f".env.{env_name}"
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


def env_int(name, default):
    raw = os.getenv(name, str(default))
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def default_workers():
    """返回当前环境的默认 worker 进程数。

    测试环境默认 1 个 worker,便于排查问题、减少测试机资源占用,并避免多进程导致日志顺序
    更难阅读。生产环境默认 3 个 worker,在不额外配置的情况下提供基础并发能力和进程隔离。
    如果部署机器资源更高或更低,可通过 ``GUNICORN_WORKERS`` 覆盖。
    """
    return 1 if os.getenv("GUNICORN_ENV_NAME", "prod") == "test" else 3


def default_threads():
    """返回当前环境的默认每 worker 线程数。

    测试环境默认 1 个线程,保持行为更可预测。生产环境默认 2 个线程,让同步 worker 在遇到
    轻量 I/O 等待时具备基本并发能力。若业务请求主要是 CPU 密集型,应谨慎增大线程数。
    """
    return 1 if os.getenv("GUNICORN_ENV_NAME", "prod") == "test" else 2


# 日志目录固定放在 Backend/logs 下。Compose 把 DEPLOY_ROOT/shared/logs 挂载到
# 容器内 /app/Backend/logs,因此 Django 日志和 Gunicorn 日志最终都能落到同一宿主机目录。
LOG_DIR = Path(__file__).resolve().parent / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
# 轮转参数与 Django 日志共用同一组环境变量:单文件默认 300MB,保留 10 个历史文件。
LOG_MAX_BYTES = env_int("DJANGO_LOG_MAX_BYTES", 300 * 1024 * 1024)
LOG_BACKUP_COUNT = env_int("DJANGO_LOG_BACKUP_COUNT", 10)

# 网络监听地址。默认监听容器内 0.0.0.0:8000,由 docker-compose 的 ports 映射到宿主机端口。
bind = os.getenv("GUNICORN_BIND", "0.0.0.0:8000")

# 并发配置。优先读取环境变量文件或 compose environment;未配置时按 test/prod 给默认值。
workers = env_int("GUNICORN_WORKERS", default_workers())
threads = env_int("GUNICORN_THREADS", default_threads())

# worker 类型。threads > 1 时显式使用 gthread(避免声明 sync 却被 Gunicorn 隐式切换),
# 单线程场景保持 sync;如需 gevent 等异步 worker 可通过 GUNICORN_WORKER_CLASS 显式覆盖。
worker_class = os.getenv("GUNICORN_WORKER_CLASS", "gthread" if threads > 1 else "sync")

# 请求超时配置:
# - timeout: 单个请求超过该秒数未响应时,worker 会被 Gunicorn 重启;
# - graceful_timeout: 优雅重启时等待 worker 退出的最长时间;
# - keepalive: HTTP keep-alive 连接保持时间。
timeout = env_int("GUNICORN_TIMEOUT", 60)
graceful_timeout = env_int("GUNICORN_GRACEFUL_TIMEOUT", 30)
keepalive = env_int("GUNICORN_KEEPALIVE", 2)

# worker 临时目录。Linux 容器里使用 /dev/shm 可减少磁盘 I/O;若运行环境没有该目录,
# 可通过 GUNICORN_WORKER_TMP_DIR 覆盖。
worker_tmp_dir = os.getenv("GUNICORN_WORKER_TMP_DIR", "/dev/shm")

# Gunicorn 自身日志,Django 应用日志由 settings/base.py 的 LOGGING 管理:
# - gunicorn.error(启动、worker 超时与重启等):写 gunicorn-error.log,同时输出到 stderr(docker logs)
# - gunicorn.access(每个请求一行):只写 gunicorn-access.log,避免 docker logs 被访问记录刷屏
# 两个文件都用 ConcurrentRotatingFileHandler 按大小轮转,master 和多个 worker 写同一文件时用文件锁协调。
# 不截获 worker 的 stdout/stderr(Gunicorn 默认),Django 的终端日志直接进入 docker logs。
loglevel = os.getenv("GUNICORN_LOG_LEVEL", "info")
# 在默认格式后追加耗时(毫秒)和响应头 X-Request-Id,可按 rid 关联 django.log 中的同一请求。
# 使用 %(m)s %(U)s %(H)s 替代 %(r)s,避免把明文 Query String(如 ?token=...)落盘到访问日志。
access_log_format = '%(h)s %(l)s %(u)s %(t)s "%(m)s %(U)s %(H)s" %(s)s %(b)s "%(f)s" "%(a)s" %(M)sms rid=%({x-request-id}o)s'

# 多 Worker 模式下为官方 prometheus_client 自动配置 mmap 多进程聚合目录,
# 并在 master 启动时清理残留文件、worker 退出时标记死进程,避免 Counter Reset 假尖峰。
_configured_mp_dir = os.getenv("PROMETHEUS_MULTIPROC_DIR") or os.getenv("METRICS_MULTIPROC_DIR")
if workers > 1 and not _configured_mp_dir:
    _mp_base = Path(worker_tmp_dir) if Path(worker_tmp_dir).is_dir() else LOG_DIR
    _mp_dir = _mp_base / "apptemplate-metrics"
    try:
        _mp_dir.mkdir(parents=True, exist_ok=True)
        os.environ["PROMETHEUS_MULTIPROC_DIR"] = str(_mp_dir)
        os.environ["METRICS_MULTIPROC_DIR"] = str(_mp_dir)
    except OSError:
        pass
elif _configured_mp_dir:
    os.environ["PROMETHEUS_MULTIPROC_DIR"] = _configured_mp_dir


def on_starting(server):
    """Gunicorn 主进程启动时清理旧实例残留的 Prometheus mmap 文件。"""
    mp_dir = os.getenv("PROMETHEUS_MULTIPROC_DIR")
    if mp_dir and Path(mp_dir).is_dir():
        for stale in Path(mp_dir).glob("*.db"):
            with suppress(OSError):
                stale.unlink()


def child_exit(server, worker):
    """Worker 退出或因 max_requests 回收时通知 prometheus_client 清理其进程级 gauge。"""
    if os.getenv("PROMETHEUS_MULTIPROC_DIR"):
        from prometheus_client import multiprocess

        multiprocess.mark_process_dead(worker.pid)


def _rotating_file(filename, formatter):
    return {
        "class": "concurrent_log_handler.ConcurrentRotatingFileHandler",
        "filename": str(LOG_DIR / filename),
        "maxBytes": LOG_MAX_BYTES,
        "backupCount": LOG_BACKUP_COUNT,
        "encoding": "utf-8",
        "formatter": formatter,
    }


# Gunicorn 把本配置合并到其默认日志配置上(顶层键整体覆盖),因此 root 也需显式给出。
logconfig_dict = {
    "version": 1,
    "disable_existing_loggers": False,
    "root": {"level": "INFO", "handlers": []},
    "formatters": {
        "generic": {
            "format": "%(asctime)s [%(process)d] [%(levelname)s] %(message)s",
            "datefmt": "[%Y-%m-%d %H:%M:%S %z]",
        },
        "access": {"format": "%(message)s"},
    },
    "handlers": {
        "error_console": {
            "class": "logging.StreamHandler",
            "formatter": "generic",
            "stream": "ext://sys.stderr",
        },
        "error_file": _rotating_file("gunicorn-error.log", "generic"),
        "access_file": _rotating_file("gunicorn-access.log", "access"),
    },
    "loggers": {
        "gunicorn.error": {
            "level": loglevel.upper(),
            "handlers": ["error_console", "error_file"],
            "propagate": False,
        },
        "gunicorn.access": {"level": "INFO", "handlers": ["access_file"], "propagate": False},
    },
}

# worker 请求数回收策略。生产默认开启温和回收(1000 ± 100)防止长期运行内存膨胀,
# 测试环境默认关闭(0)以减少干扰;均可通过环境变量覆盖。
_default_max_requests = 0 if os.getenv("GUNICORN_ENV_NAME", "prod") == "test" else 1000
_default_max_requests_jitter = 0 if _default_max_requests == 0 else 100
max_requests = env_int("GUNICORN_MAX_REQUESTS", _default_max_requests)
max_requests_jitter = env_int("GUNICORN_MAX_REQUESTS_JITTER", _default_max_requests_jitter)
