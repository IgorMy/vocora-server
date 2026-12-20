import logging

import pytest
from fastapi.middleware.cors import CORSMiddleware
from httpx import AsyncClient

from src.main import app
from src.shared.config import Settings, settings
from src.shared.log_config import configure_logging


def make_settings(**env: str) -> Settings:
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        api_token="t",
        postgres_user="u",
        postgres_password="p",
        postgres_db="d",
        **env,
    )


def test_cors_origins_empty_by_default() -> None:
    assert make_settings().cors_origins == []


def test_cors_origins_empty_string_is_empty_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "")
    assert make_settings().cors_origins == []


def test_cors_origins_comma_separated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "https://a.example, https://b.example")
    assert make_settings().cors_origins == ["https://a.example", "https://b.example"]


def test_log_level_defaults_to_info_and_is_case_insensitive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert make_settings().log_level == "INFO"
    monkeypatch.setenv("LOG_LEVEL", "warning")
    assert make_settings().log_level == "WARNING"


def test_invalid_log_level_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "VERBOSE")
    with pytest.raises(ValueError):
        _ = make_settings()


def test_configure_logging_applies_level(monkeypatch: pytest.MonkeyPatch) -> None:
    root = logging.getLogger()
    previous = root.level
    monkeypatch.setattr(settings, "log_level", "WARNING")
    try:
        configure_logging()
        assert root.level == logging.WARNING
        assert not logging.getLogger("src.any").isEnabledFor(logging.INFO)
    finally:
        root.setLevel(previous)


def test_app_registers_cors_with_configured_origins() -> None:
    cors = [m for m in app.user_middleware if m.cls is CORSMiddleware]
    assert len(cors) == 1
    assert cors[0].kwargs["allow_origins"] == settings.cors_origins


async def test_no_cors_headers_without_configured_origins(client: AsyncClient) -> None:
    response = await client.get("/health", headers={"Origin": "https://ejemplo.com"})
    assert "access-control-allow-origin" not in response.headers
