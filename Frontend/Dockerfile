ARG NGINX_IMAGE=nginx:1.30.5-alpine
FROM ${NGINX_IMAGE}

# Build from the repository root after npm run build.
# The deployment controller publishes this immutable dist to the shared release tree.
COPY Frontend/dist/ /opt/apptemplate/dist/
COPY Deploy/nginx/default.conf.template /etc/nginx/templates/default.conf.template

# Keep Nginx variables such as $uri intact when the official entrypoint renders the template.
ENV NGINX_ENVSUBST_FILTER="^API_UPSTREAM$" API_UPSTREAM="127.0.0.1:9"

RUN mkdir -p /srv/frontend /srv/backend-static /srv/backend-media
EXPOSE 80
