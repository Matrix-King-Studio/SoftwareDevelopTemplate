#!/bin/sh
set -eu

GUNICORN_ENV_NAME=${GUNICORN_ENV_NAME:-prod}
case "$GUNICORN_ENV_NAME" in
    test|prod) ;;
    *) echo "GUNICORN_ENV_NAME must be test or prod" >&2; exit 2 ;;
esac
export DJANGO_SETTINGS_MODULE="Backend.settings.$GUNICORN_ENV_NAME"

cd /app/Backend
case "${1:-}" in
    check-migrations) exec python manage.py migrate --check --noinput ;;
    migrate) exec python manage.py migrate --noinput ;;
    collectstatic) exec python manage.py collectstatic --noinput ;;
    *) echo "Usage: backend-init.sh check-migrations|migrate|collectstatic" >&2; exit 2 ;;
esac
