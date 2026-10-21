# One image for every role: `topscout api`, `topscout worker --queue ...`, `topscout migrate`.
# The web app is built here too and served by the API (api/web.py), so the client and the
# API it was generated against always ship and roll back together.
FROM node:20-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.12.17 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, so source edits don't re-download them.
COPY pyproject.toml uv.lock ./
COPY engine/pyproject.toml engine/pyproject.toml
COPY topscout/pyproject.toml topscout/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package topscout --no-install-workspace
COPY engine/src engine/src
COPY topscout/src topscout/src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package topscout --no-editable

FROM python:3.13-slim
RUN useradd --system --uid 10001 --no-create-home topscout
COPY --from=build /app/.venv /app/.venv
COPY --from=web /web/dist /app/web
# The behind-the-scenes pages: plain static files, served from the web root as well.
COPY docs/behind-the-scenes /app/web/docs/behind-the-scenes
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
USER topscout
EXPOSE 8000
ENTRYPOINT ["topscout"]
CMD ["api"]
