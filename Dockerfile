# Use only what Docker's classic builder knows as well. Many computers have no BuildKit.

# 1. The interface.
FROM node:22-bookworm-slim AS web
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY src/blutbild_buddy/allowed_licences.json /build/src/blutbild_buddy/
COPY web/ ./
RUN npm run build

# 2. The Python packages, in the versions of uv.lock.
FROM python:3.13-slim-bookworm AS python
RUN pip install --no-cache-dir "uv==0.11.32"
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache
COPY hatch_build.py README.md LICENSE ./
COPY src/ src/
COPY --from=web /build/src/blutbild_buddy/web/ src/blutbild_buddy/web/
RUN uv sync --frozen --no-dev --no-editable --no-cache

# 3. Only what is needed to run. Debian 12 also works with the old kernel of a NAS.
FROM python:3.13-slim-bookworm
COPY --from=python /app/.venv /app/.venv
# Open like /tmp, so that any user number from compose.yaml can use a new volume.
RUN mkdir -m 1777 /data
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    BLUTBILD_DATA=/data BLUTBILD_HOST=0.0.0.0 BLUTBILD_PORT=8421
VOLUME /data
EXPOSE 8421
USER 1000:1000
HEALTHCHECK --interval=2m --timeout=10s --start-period=1m \
    CMD ["python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:8421/api/health', timeout=8)"]
CMD ["blutbild-buddy", "serve"]
