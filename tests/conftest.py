import os

# Settings is built when src is imported and reads the environment first (it wins
# over .env), so the test values are set before any import from src
os.environ.update(
    {
        "API_TOKEN": "test-token",
        "POSTGRES_USER": "test",
        "POSTGRES_PASSWORD": "test",
        "POSTGRES_DB": "test",
    }
)

from collections.abc import AsyncIterator, Iterator  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from src.main import app  # noqa: E402
from src.shared import rate_limit  # noqa: E402
from src.shared.config import Settings, settings  # noqa: E402

TEST_TOKEN = "test-token"


@pytest.fixture
def test_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """The shared settings, with its folders moved to tmp_path."""
    monkeypatch.setattr(settings, "recordings_dir", tmp_path / "recordings")
    monkeypatch.setattr(settings, "whisper_model_dir", tmp_path / "models")
    return settings


@pytest.fixture(autouse=True)
def reset_rate_limits() -> Iterator[None]:
    """The limits are kept in memory per process: start every test from zero."""
    rate_limit.limiter.reset()
    rate_limit._global_limiter.storage.reset()  # pyright: ignore[reportPrivateUsage]
    yield


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """
    Client for the app without running its lifespan: no Postgres, no procrastinate.
    Dependencies that need them are replaced with app.dependency_overrides.
    """
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client
    app.dependency_overrides.clear()


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {TEST_TOKEN}"}
