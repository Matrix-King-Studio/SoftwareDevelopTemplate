# Build from the repository root: docker build -f Backend/Dockerfile .
FROM python:3.10-slim-bookworm AS wheels
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential default-libmysqlclient-dev pkg-config \
    && rm -rf /var/lib/apt/lists/*
COPY Backend/requirements.txt /tmp/requirements.txt
RUN pip wheel --retries 5 --timeout 120 --wheel-dir /wheels -r /tmp/requirements.txt

FROM python:3.10-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai
RUN apt-get update && apt-get install -y --no-install-recommends libmariadb3 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app/Backend
COPY --from=wheels /wheels /wheels
COPY Backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --no-index --find-links /wheels -r requirements.txt \
    && rm -rf /wheels \
    && groupadd -r -g 1000 app \
    && useradd -r -u 1000 -g app -d /app/Backend -s /sbin/nologin app \
    && mkdir -p logs media static \
    && chown -R app:app /app/Backend

# Explicit copies exclude local env files, credentials, virtualenvs and runtime data.
COPY --chown=app:app Backend/Backend ./Backend
COPY --chown=app:app Backend/manage.py Backend/gunicorn_config.py ./
COPY Deploy/scripts/backend-entrypoint.sh Deploy/scripts/backend-init.sh \
     Deploy/scripts/healthcheck.py /app/Deploy/scripts/
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=15s --start-period=30s --retries=6 \
    CMD ["python", "/app/Deploy/scripts/healthcheck.py"]
ENTRYPOINT ["sh", "/app/Deploy/scripts/backend-entrypoint.sh"]
