from pathlib import Path

from src.shared.config import Settings

ENV_EXAMPLE = Path(__file__).resolve().parents[2] / ".env.example"


def read_env_example() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        name, _, value = stripped.partition("=")
        values[name.strip()] = value.strip()
    return values


def test_env_example_documents_every_settings_field() -> None:
    documented = read_env_example()
    missing = [
        name.upper() for name in Settings.model_fields if name.upper() not in documented
    ]
    assert missing == []


def test_env_example_documents_recordings_dir_and_postgres_host() -> None:
    documented = read_env_example()
    assert documented["RECORDINGS_DIR"] == "data/recordings"
    assert documented["POSTGRES_HOST"] == "localhost"


def test_env_example_secrets_are_empty() -> None:
    documented = read_env_example()
    assert documented["API_TOKEN"] == ""
    assert documented["POSTGRES_PASSWORD"] == ""


def test_env_example_documents_recording_purge_days() -> None:
    documented = read_env_example()
    assert documented["RECORDING_PURGE_DAYS"] == "30"
