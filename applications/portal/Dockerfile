ARG CLOUDHARNESS_DJANGO

FROM node:24.24.0 AS frontend

ENV APP_DIR=/app

WORKDIR ${APP_DIR}
COPY /frontend/package.json ${APP_DIR}
COPY /frontend/yarn.lock ${APP_DIR}
RUN yarn install --frozen-lockfile --network-timeout 600000

COPY /frontend ${APP_DIR}
RUN yarn build

#####

FROM $CLOUDHARNESS_DJANGO

RUN apt-get update && apt-get install -y --no-install-recommends \
    postgresql-client nginx supervisor \
    && apt-get clean

WORKDIR ${APP_DIR}
RUN mkdir -p ${APP_DIR}/static/www

COPY /backend/pyproject.toml /backend/uv.lock ${APP_DIR}/
# Export the pinned tree from uv.lock (--frozen = no re-resolution; hashes are
# kept and verified) and install it additively into the system Python.
# Deliberately "uv pip install -r" rather than "uv sync": sync would prune the
# packages the cloudharness base images installed, breaking cloudharness.
RUN --mount=type=cache,target=/root/.cache python -m pip install uv==0.13.13 && \
    uv export --frozen --no-dev --no-emit-project --format requirements-txt --output-file /tmp/requirements.lock && \
    UV_LINK_MODE=copy uv pip install --system -r /tmp/requirements.lock && \
    rm -f /tmp/requirements.lock

COPY /backend ${APP_DIR}
RUN --mount=type=cache,target=/root/.cache UV_LINK_MODE=copy uv pip install --system -e .
RUN python3 manage.py collectstatic --noinput

COPY --from=frontend /app/dist ${APP_DIR}/www
ENV DJANGO_SETTINGS_MODULE=portal.settings
# COPY default nginx configuration
COPY /deploy/resources/nginx.conf /etc/nginx/nginx.conf

EXPOSE 80 8000
COPY /deploy/resources/supervisord.properties /etc/supervisor/conf.d/supervisord.properties

CMD ["supervisord", "-c", "/etc/supervisor/conf.d/supervisord.properties"]