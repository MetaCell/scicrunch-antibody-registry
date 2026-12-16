ARG CLOUDHARNESS_DJANGO

FROM $CLOUDHARNESS_DJANGO

# Stateless Django Ninja API: no database, no static files, no frontend.
# The base image provides APP_DIR and the cloudharness libraries.
ENV PORT=8080
ENV WORKERS=2
ENV DJANGO_SETTINGS_MODULE=django_baseapp.settings

WORKDIR ${APP_DIR}

COPY backend/pyproject.toml backend/uv.lock ${APP_DIR}/
# Export the pinned tree from uv.lock (--frozen = no re-resolution; hashes are
# kept and verified) and install it additively into the system Python.
# Deliberately "uv pip install -r" rather than "uv sync": sync would prune the
# packages the cloudharness base images installed, breaking cloudharness.
RUN --mount=type=cache,target=/root/.cache python -m pip install uv==0.13.13 && \
    uv export --frozen --no-dev --no-emit-project --format requirements-txt --output-file /tmp/requirements.lock && \
    UV_LINK_MODE=copy uv pip install --system -r /tmp/requirements.lock && \
    rm -f /tmp/requirements.lock

COPY backend ${APP_DIR}
RUN --mount=type=cache,target=/root/.cache UV_LINK_MODE=copy uv pip install --system -e .

EXPOSE 8080

# exec: uvicorn becomes PID 1 and receives the pod's SIGTERM directly
CMD ["sh", "-c", "exec uvicorn --workers ${WORKERS} --host 0.0.0.0 --port ${PORT} django_baseapp.asgi:application"]
