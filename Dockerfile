# 阶段 1：构建 React + Vite 前端静态资源
FROM node:22-alpine AS frontend-builder
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# 阶段 2：通过 uv 安装 Python 3.12 后端依赖
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS backend-builder
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/src ./src
RUN uv sync --frozen --no-dev --no-editable

# 阶段 3：最小化非 root 运行时镜像，同源提供 Vite 构建产物与 FastAPI 服务
FROM python:3.12-slim-bookworm AS runtime
WORKDIR /app

RUN groupadd --gid 10001 wings \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin wings

COPY --from=backend-builder --chown=wings:wings /app/.venv /app/.venv
COPY --chown=wings:wings backend/alembic.ini /app/alembic.ini
COPY --chown=wings:wings backend/alembic /app/alembic
COPY --chown=wings:wings config /app/config
COPY --from=frontend-builder --chown=wings:wings /frontend/dist /app/frontend_dist

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    ALEMBIC_INI_PATH="/app/alembic.ini" \
    CONFIG_DIR="/app/config" \
    FRONTEND_DIST_DIR="/app/frontend_dist"

USER wings
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]

CMD ["python", "-m", "wings.api.bootstrap"]
