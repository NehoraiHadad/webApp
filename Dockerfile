FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:${PATH}"
WORKDIR /app

FROM base AS deps
COPY pyproject.toml uv.lock ./
RUN --mount=type=secret,id=build_ca,target=/etc/ssl/certs/ca-certificates.crt \
    pip install --cert /etc/ssl/certs/ca-certificates.crt --no-cache-dir uv==0.13.9 && \
    uv sync --system-certs --locked --no-install-project --no-dev

FROM base
ENV OMEGA_INSTANCE=/data OMEGA_LOG_FILE=/data/logs/web.log
RUN mkdir -p /data/servers /data/logs && chown -R 10001:10001 /data
COPY --from=deps /app/.venv /app/.venv
COPY --chmod=u=rwX,go=rX omegaApp/ ./omegaApp/
USER 10001:10001
EXPOSE 8080
CMD ["waitress-serve", "--listen=0.0.0.0:8080", "--call", "omegaApp:create_app"]
