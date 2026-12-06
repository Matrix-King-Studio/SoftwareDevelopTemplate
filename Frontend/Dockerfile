ARG NGINX_IMAGE=nginx:1.30.5-alpine
FROM ${NGINX_IMAGE}

# Build from the repository root after npm run build.
# The deployment controller publishes this immutable dist to the shared release tree.
COPY Frontend/dist/ /opt/apptemplate/dist/
COPY Deploy/nginx/default.conf.template /etc/nginx/templates/default.conf.template

# Keep Nginx variables such as $uri intact when the official entrypoint renders the template.
ENV NGINX_ENVSUBST_FILTER="^(API_UPSTREAM|ADMIN_URL_PATH)$" \
    API_UPSTREAM="127.0.0.1:9" \
    ADMIN_URL_PATH="admin"

# 以非 root 的 nginx 用户运行：将监听端口切至 8080，移出仅 root 可用的 user 指令并赋予运行目录归属权。
RUN mkdir -p /srv/frontend /srv/backend-static /srv/backend-media /var/cache/nginx /var/log/nginx /etc/nginx/conf.d \
    && touch /tmp/nginx.pid \
    && sed -i '/^\s*user\s\+/d' /etc/nginx/nginx.conf \
    && sed -i 's|pid\s\+/run/nginx\.pid;|pid /tmp/nginx.pid;|g' /etc/nginx/nginx.conf \
    && chown -R nginx:nginx /var/cache/nginx /var/log/nginx /etc/nginx/conf.d /tmp/nginx.pid
USER nginx
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD ["wget", "-q", "--spider", "http://127.0.0.1:8080/"]
