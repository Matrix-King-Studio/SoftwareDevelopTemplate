#!/bin/sh
set -eu

GUNICORN_ENV_NAME=${GUNICORN_ENV_NAME:-prod}
case "$GUNICORN_ENV_NAME" in
    test|prod) ;;
    *) echo "GUNICORN_ENV_NAME must be test or prod" >&2; exit 2 ;;
esac
export GUNICORN_ENV_NAME
export DJANGO_SETTINGS_MODULE="Backend.settings.$GUNICORN_ENV_NAME"

cd /app/Backend
exec gunicorn -c gunicorn_config.py "Backend.wsgi_$GUNICORN_ENV_NAME:application"
