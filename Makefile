COMPOSE := docker compose -f docker/compose.yaml --env-file .env

.PHONY: database migrate local_dev worker download_model model_manifest up test

# Start only the PostgreSQL service in the background and wait until it is healthy
database:
	$(COMPOSE) up -d --wait --build database

# Apply pending database migrations
migrate: database
	uv run alembic upgrade head

# Run the API locally with auto-reload, on API_PORT from .env, after migrating the database
local_dev: migrate
	uv run --env-file .env sh -c 'fastapi dev --port "$$API_PORT"'

# Run the queue worker that processes recordings, after migrating the database
worker: migrate
	uv run python -m src.worker

# Download the transcription model set in WHISPER_MODEL into WHISPER_MODEL_DIR
download_model:
	uv run python -m src.shared.transcription.download

# (Re)create the SHA-512 manifest of an already downloaded model, without downloading it
model_manifest:
	uv run python -m src.shared.transcription.manifest

# Build and start the whole app in Docker (database, migrations, api and worker).
# The data folders are created first: if Docker had to create them for the bind
# mounts they would belong to root, and the containers' user couldn't write in them.
up:
	mkdir -p data/recordings data/models
	$(COMPOSE) up -d --wait --build

# Run the unit tests (no database, Docker or model needed)
test:
	uv run pytest
