# One image for every role: `topscout api`, `topscout worker --queue ...`, `topscout migrate`.
# The web app is built here too and served by the API (api/web.py), so the client and the
# API it was generated against always ship and roll back together.
#
# Layer caching: every stage copies only what its next step needs, least-changing first.
# The final image keeps third-party packages, our own code, the web build and the static
# docs in separate layers, so a code edit ships a small layer, not the whole virtualenv.
FROM ghcr.io/astral-sh/uv:0.12.17 AS uv

FROM node:20-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
# Only the build inputs: openapi.json, test config and local tsbuildinfo don't affect it.
COPY web/tsconfig.json web/vite.config.ts web/index.html ./
COPY web/public public
COPY web/src src
RUN npm run build

# Third-party dependencies only: rebuilt when uv.lock or a pyproject changes, not on code edits.
FROM python:3.13-slim AS deps
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY engine/pyproject.toml engine/pyproject.toml
COPY topscout/pyproject.toml topscout/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package topscout --no-install-workspace

# Our two packages as wheels, installed on top of the deps layer in the final stage.
FROM deps AS wheels
COPY engine/src engine/src
COPY topscout/src topscout/src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv build --all-packages --wheel --out-dir /wheels

FROM python:3.13-slim
RUN useradd --system --uid 10001 --no-create-home topscout
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
EXPOSE 8000
# Big and stable: third-party packages.
COPY --link --from=deps /app/.venv /app/.venv
# Small and frequent: our code (only the files it adds to the venv end up in this layer).
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=from=wheels,source=/wheels,target=/wheels \
    uv pip install --python /app/.venv/bin/python --no-deps --compile-bytecode /wheels/*.whl
# --link: a web or docs change replaces only its own layer, the ones above stay as they are.
COPY --link --from=web /web/dist /app/web
# The behind-the-scenes pages: plain static files, served from the web root as well.
COPY --link docs/behind-the-scenes /app/web/docs/behind-the-scenes
USER topscout
ENTRYPOINT ["topscout"]
CMD ["api"]
