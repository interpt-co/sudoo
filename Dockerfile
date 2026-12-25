# Production image for sudoo-mcp (http-bridge / streamable-http / stdio)
# Non-root (uid 10001) and safe with readOnlyRootFilesystem: true.
FROM python:3.13-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.10.1 /uv /usr/local/bin/uv

ENV UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GIT_PYTHON_REFRESH=quiet \
    SUDOO_CACHE_DIR=/data/snapshots_v4 \
    SUDOO_AUTO_DOWNLOAD=0 \
    SUDOO_MCP_PROFILE=v2 \
    SUDOO_MCP_TRANSPORT=http-bridge \
    SUDOO_MCP_HOST=0.0.0.0 \
    SUDOO_MCP_PORT=8765

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY sudoo ./sudoo

RUN uv venv /app/.venv \
    && uv pip install --python /app/.venv/bin/python ".[http]"

ENV PATH=/app/.venv/bin:$PATH HOME=/tmp

# Optionally bake pre-built Community v4 snapshots into the image at build time.
# A container cannot fetch newer data later, so the build fails when the current data is not published yet.
ARG PREFETCH_VERSIONS="16.0 17.0 18.0 19.0 20.0"
RUN mkdir -p /data/snapshots_v4 \
    && if [ -n "$PREFETCH_VERSIONS" ]; then \
         sudoo snapshot pull $PREFETCH_VERSIONS --output /data/snapshots_v4 --require-current; \
       fi \
    && chmod -R a+rX,go-w /app /data/snapshots_v4

RUN groupadd -g 10001 sudoo && useradd -u 10001 -g 10001 -M -d /tmp -s /usr/sbin/nologin sudoo
USER 10001:10001

EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=3)" || exit 1

CMD ["sudoo-mcp"]
