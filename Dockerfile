FROM node:26-alpine
RUN apk add --no-cache bash make curl git github-cli
RUN npm install --global pnpm@12.11.2
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv
ENV UV_PYTHON_INSTALL_DIR=/opt/python UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy
RUN uv python install 3.14
COPY .dependency-seed /opt/incident-dependency-seed
COPY .dependency-seed-live /opt/incident-dependency-seed-live
RUN pnpm --dir /opt/incident-dependency-seed install --frozen-lockfile --ignore-scripts --store-dir /opt/incident-pnpm-store \
    && pnpm --dir /opt/incident-dependency-seed-live install --frozen-lockfile --ignore-scripts --store-dir /opt/incident-pnpm-store
ENV APP_PNPM_STORE=/opt/incident-pnpm-store
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen
COPY . .
HEALTHCHECK CMD curl -fsS "http://127.0.0.1:${PORT:-8080}/health" || exit 1
CMD ["make", "start"]
