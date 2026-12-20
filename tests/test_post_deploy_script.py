import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parent.parent / ".github" / "scripts" / "post_deploy.sh"
)
TOKEN = "s3cr3t-token-value"

FAKE_CURL = """#!/usr/bin/env bash
url="${@: -1}"
name=$(basename "$url")
echo "$*" >> "$FAKE_DIR/curl.log"
if [ -f "$FAKE_DIR/rolled_back" ] && [ -f "$FAKE_DIR/$name.after" ]; then
  cat "$FAKE_DIR/$name.after"
elif [ -f "$FAKE_DIR/$name.code" ]; then
  cat "$FAKE_DIR/$name.code"
else
  printf 200
fi
"""

FAKE_GIT = """#!/usr/bin/env bash
echo "git $*" >> "$FAKE_DIR/calls.log"
case "$1" in
  diff)
    if [ -f "$FAKE_DIR/migrations" ]; then exit 1; fi
    exit 0
    ;;
  reset)
    touch "$FAKE_DIR/rolled_back"
    exit 0
    ;;
esac
exit 0
"""

FAKE_MAKE = """#!/usr/bin/env bash
echo "make $*" >> "$FAKE_DIR/calls.log"
exit 0
"""


class Scenario:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.bin.mkdir()
        for name, body in (("curl", FAKE_CURL), ("git", FAKE_GIT), ("make", FAKE_MAKE)):
            path = self.bin / name
            path.write_text(body)
            path.chmod(path.stat().st_mode | stat.S_IEXEC)
        (root / ".env").write_text(f"API_PORT=8123\nAPI_TOKEN={TOKEN}\n")

    def set_code(self, name: str, code: int, after: int | None = None) -> None:
        (self.root / f"{name}.code").write_text(str(code))
        if after is not None:
            (self.root / f"{name}.after").write_text(str(after))

    def with_migrations(self) -> None:
        (self.root / "migrations").touch()

    def calls(self) -> str:
        path = self.root / "calls.log"
        return path.read_text() if path.exists() else ""

    def run(self) -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "FAKE_DIR": str(self.root),
            "ENV_FILE": str(self.root / ".env"),
            "POST_DEPLOY_TIMEOUT": "1",
            "POST_DEPLOY_INTERVAL": "1",
        }
        return subprocess.run(
            ["bash", str(SCRIPT), "abc123"],
            env=env,
            capture_output=True,
            text=True,
            cwd=self.root,
            check=False,
        )


@pytest.fixture
def scenario(tmp_path: Path) -> Scenario:
    return Scenario(tmp_path)


def test_healthy_deploy_exits_zero(scenario: Scenario) -> None:
    result = scenario.run()

    assert result.returncode == 0
    assert "reset" not in scenario.calls()


def test_worker_down_without_migrations_rolls_back(scenario: Scenario) -> None:
    scenario.set_code("worker", 503, after=200)

    result = scenario.run()

    assert result.returncode != 0
    calls = scenario.calls()
    assert "git reset --hard abc123" in calls
    assert "make up" in calls
    assert "rolling back" in result.stdout
    assert "previous version is healthy" in result.stdout + result.stderr


def test_rollback_with_previous_version_unhealthy(scenario: Scenario) -> None:
    scenario.set_code("worker", 503)

    result = scenario.run()

    assert result.returncode != 0
    assert "git reset --hard abc123" in scenario.calls()
    assert "NOT healthy" in result.stdout


def test_model_down_with_migrations_does_not_roll_back(scenario: Scenario) -> None:
    scenario.with_migrations()
    scenario.set_code("model", 503)

    result = scenario.run()

    assert result.returncode != 0
    calls = scenario.calls()
    assert "reset" not in calls
    assert "make up" not in calls
    assert "migrations" in result.stdout
    assert "human decides" in result.stdout


def test_token_is_never_printed(scenario: Scenario) -> None:
    scenario.set_code("model", 503)

    result = scenario.run()

    output = result.stdout + result.stderr
    assert TOKEN not in output.replace(f"::add-mask::{TOKEN}", "")


def test_token_is_sent_only_to_protected_endpoints(scenario: Scenario) -> None:
    scenario.run()

    lines = (scenario.root / "curl.log").read_text().splitlines()
    for line in lines:
        if line.endswith("/health/server/live"):
            assert TOKEN not in line
        else:
            assert f"Bearer {TOKEN}" in line


def test_missing_argument_fails(scenario: Scenario) -> None:
    result = subprocess.run(
        ["bash", str(SCRIPT)], capture_output=True, text=True, check=False
    )

    assert result.returncode == 2
