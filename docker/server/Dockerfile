FROM python:3.14-slim AS base

COPY --from=ghcr.io/astral-sh/uv:0.12.23 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

COPY pyproject.toml uv.lock ./

FROM base AS test

RUN uv sync --frozen --no-install-project

COPY alembic.ini ./
COPY alembic ./alembic
COPY src ./src
COPY tests ./tests
COPY .env.example ./

CMD ["sh", "-c", "ruff check && ruff format --check && basedpyright && pytest"]

FROM base AS production

RUN uv sync --frozen --no-dev --no-install-project

COPY alembic.ini ./
COPY alembic ./alembic
COPY src ./src

RUN useradd --create-home --uid 1000 vocora \
    && mkdir -p data/recordings data/models \
    && chown -R vocora:vocora data
USER vocora

EXPOSE 8000

CMD ["fastapi", "run", "--host", "0.0.0.0", "--port", "8000"]
