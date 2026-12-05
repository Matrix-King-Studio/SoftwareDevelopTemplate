#!/bin/sh
# 独立 Celery 容器入口脚本，支持 CELERY_ROLE=worker 或 beat。
set -eu

GUNICORN_ENV_NAME=${GUNICORN_ENV_NAME:-prod}
case "$GUNICORN_ENV_NAME" in
    dev|test|prod) ;;
    *) echo "GUNICORN_ENV_NAME must be dev, test or prod" >&2; exit 2 ;;
esac
export GUNICORN_ENV_NAME
export DJANGO_SETTINGS_MODULE="Backend.settings.$GUNICORN_ENV_NAME"

ROLE="${1:-${CELERY_ROLE:-worker}}"
LOG_LEVEL="${CELERY_LOG_LEVEL:-info}"
CONCURRENCY="${CELERY_CONCURRENCY:-2}"
QUEUES="${CELERY_QUEUES:-default}"

cd /app/Backend
case "$ROLE" in
    worker)
        exec celery -A Backend worker \
            --loglevel="$LOG_LEVEL" \
            --concurrency="$CONCURRENCY" \
            --queues="$QUEUES" \
            --max-tasks-per-child="${CELERY_MAX_TASKS_PER_CHILD:-500}"
        ;;
    beat)
        mkdir -p /var/run/celery
        exec celery -A Backend beat \
            --loglevel="$LOG_LEVEL" \
            --schedule=/var/run/celery/celerybeat-schedule
        ;;
    *)
        echo "Usage: celery-entrypoint.sh worker|beat" >&2
        exit 2
        ;;
esac
