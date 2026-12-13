import tomllib
from pathlib import Path

from pydantic import BaseModel

_PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


class _Project(BaseModel):
    version: str


class _Pyproject(BaseModel):
    project: _Project


def read_version() -> str:
    with _PYPROJECT.open("rb") as f:
        return _Pyproject.model_validate(tomllib.load(f)).project.version


VERSION = read_version()

API_PREFIX = f"/v{VERSION.split('.')[0]}"

DOCS_URL = f"{API_PREFIX}/docs"
OPENAPI_URL = f"{API_PREFIX}/openapi.json"
