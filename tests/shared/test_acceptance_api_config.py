import importlib.util
import logging
import sys
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from src.shared import log_config
from src.shared.config import Settings, settings

ALLOWED = "https://permitido.example"
OTHER = "https://otro.example"
MB = 1024 * 1024


def load_app_with_origins(
    monkeypatch: pytest.MonkeyPatch, origins: list[str]
) -> ModuleType:
    monkeypatch.setattr(settings, "cors_origins", origins)
    path = Path(sys.modules["src.main"].__file__ or "")
    spec = importlib.util.spec_from_file_location("src.main_cors_acceptance", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "src.main_cors_acceptance", module)
    spec.loader.exec_module(module)
    return module


async def request_with_origin(module: ModuleType, origin: str, preflight: bool = False):
    async with AsyncClient(
        transport=ASGITransport(app=cast(FastAPI, module.app)), base_url="http://test"
    ) as client:
        if preflight:
            return await client.options(
                "/health",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                },
            )
        return await client.get("/health", headers={"Origin": origin})


# Escenario: Sin orígenes CORS configurados
@pytest.mark.parametrize("preflight", [False, True])
async def test_without_origins_no_cors_headers_real_app(
    monkeypatch: pytest.MonkeyPatch, preflight: bool
) -> None:
    module = load_app_with_origins(monkeypatch, [])
    response = await request_with_origin(module, "https://ejemplo.com", preflight)
    forbidden = ("access-control-allow-origin", "access-control-allow-credentials")
    assert not [h for h in response.headers.keys() if h in forbidden]


def test_default_settings_have_no_origins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert Settings(_env_file=None).cors_origins == []  # pyright: ignore[reportCallIssue]


# Escenario: Con un origen CORS configurado
async def test_configured_origin_allowed_and_other_denied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = load_app_with_origins(monkeypatch, [ALLOWED])
    allowed = await request_with_origin(module, ALLOWED)
    denied = await request_with_origin(module, OTHER)
    assert allowed.headers["access-control-allow-origin"] == ALLOWED
    assert "access-control-allow-origin" not in denied.headers


async def test_configured_origin_preflight(monkeypatch: pytest.MonkeyPatch) -> None:
    module = load_app_with_origins(monkeypatch, [ALLOWED])
    allowed = await request_with_origin(module, ALLOWED, preflight=True)
    denied = await request_with_origin(module, OTHER, preflight=True)
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == ALLOWED
    assert denied.status_code == 400
    assert "access-control-allow-origin" not in denied.headers


# Escenario: Nivel de log configurable
def test_log_level_warning_hides_info_events(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    root_logger = logging.getLogger()
    previous = root_logger.level
    monkeypatch.setenv("LOG_LEVEL", "warning")
    monkeypatch.setattr(
        log_config,
        "settings",
        Settings(_env_file=None),  # pyright: ignore[reportCallIssue]
    )
    try:
        log_config.configure_logging()
        caplog.set_level(logging.NOTSET, logger="src.shared.audit_request.log")
        caplog.set_level(logging.WARNING)
        logger = logging.getLogger("src.shared.audit_request.log")
        logger.info("evento info")
        logger.warning("evento warning")
        messages = [r.getMessage() for r in caplog.records]
        assert "evento info" not in messages
        assert "evento warning" in messages
    finally:
        root_logger.setLevel(previous)
