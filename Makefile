COMPOSE := docker compose -f docker/compose.yaml --env-file .env

.PHONY: database migrate local_dev worker download_model model_manifest up test test_local

database:
	$(COMPOSE) up -d --wait --build database

migrate: database
	uv run alembic upgrade head

local_dev: migrate
	uv run --env-file .env sh -c 'fastapi dev --port "$$API_PORT"'

worker: migrate
	uv run python -m src.worker

download_model:
	uv run python -m src.shared.transcription.download

model_manifest:
	uv run python -m src.shared.transcription.manifest

up:
	mkdir -p data/recordings data/models
	$(COMPOSE) up -d --wait --build

test:
	docker build -f docker/server/Dockerfile --target test -t vocora-server-test .
	docker run --rm vocora-server-test

test_local:
	uv run ruff check
	uv run ruff format --check
	uv run basedpyright
	uv run pytest
