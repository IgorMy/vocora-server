import os
import stat
import subprocess
from pathlib import Path
from typing import final

import pytest

SCRIPT = (
    Path(__file__).resolve().parent.parent / ".github" / "scripts" / "post_deploy.sh"
)
TOKEN = "s3cr3t-token-value"

FAKE_CURL = """#!/usr/bin/env bash
url="${@: -1}"
name=$(basename "$url")
echo "$*" >> "$FAKE_DIR/curl.log"
case " $* " in
  *" -K - "*) echo "$url $(cat)" >> "$FAKE_DIR/curl.stdin.log" ;;
esac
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
    if [ -f "$FAKE_DIR/git_error" ]; then exit 128; fi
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
if [ -f "$FAKE_DIR/rolled_back" ]; then
  [ -f "$FAKE_DIR/make_fails_after" ] && exit 1
else
  [ -f "$FAKE_DIR/make_fails" ] && exit 1
fi
exit 0
"""


@final
class Scenario:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        _ = self.bin.mkdir()
        for name, body in (("curl", FAKE_CURL), ("git", FAKE_GIT), ("make", FAKE_MAKE)):
            path = self.bin / name
            _ = path.write_text(body)
            _ = path.chmod(path.stat().st_mode | stat.S_IEXEC)
        _ = (root / ".env").write_text(f"API_PORT=8123\nAPI_TOKEN={TOKEN}\n")

    def set_code(self, name: str, code: int, after: int | None = None) -> None:
        _ = (self.root / f"{name}.code").write_text(str(code))
        if after is not None:
            _ = (self.root / f"{name}.after").write_text(str(after))

    def flag(self, name: str) -> None:
        (self.root / name).touch()

    def write_env(self, text: str) -> None:
        _ = (self.root / ".env").write_bytes(text.encode())

    def with_migrations(self) -> None:
        self.flag("migrations")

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
    _ = scenario.run()

    stdin_lines = (scenario.root / "curl.stdin.log").read_text().splitlines()
    assert len(stdin_lines) == 2
    for line in stdin_lines:
        assert not line.startswith("http://127.0.0.1:8123/health/server/live")
        assert f"Bearer {TOKEN}" in line


def test_token_is_not_in_curl_arguments(scenario: Scenario) -> None:
    _ = scenario.run()

    assert TOKEN not in (scenario.root / "curl.log").read_text()


@pytest.mark.usefixtures("scenario")
def test_missing_argument_fails() -> None:
    result = subprocess.run(
        ["bash", str(SCRIPT)], capture_output=True, text=True, check=False
    )

    assert result.returncode == 2


def test_make_up_failure_without_migrations_rolls_back(scenario: Scenario) -> None:
    scenario.flag("make_fails")

    result = scenario.run()

    assert result.returncode != 0
    calls = scenario.calls()
    assert "git reset --hard abc123" in calls
    assert calls.count("make up") == 2
    assert "previous version is healthy" in result.stdout


def test_make_up_failure_with_migrations_does_not_roll_back(
    scenario: Scenario,
) -> None:
    scenario.flag("make_fails")
    scenario.with_migrations()

    result = scenario.run()

    assert result.returncode != 0
    assert "reset" not in scenario.calls()
    assert "human decides" in result.stdout


def test_make_up_failure_during_rollback_reports_real_state(
    scenario: Scenario,
) -> None:
    scenario.flag("make_fails")
    scenario.flag("make_fails_after")

    result = scenario.run()

    assert result.returncode != 0
    assert "previous version is healthy" in result.stdout


def test_make_up_failure_during_rollback_with_dead_service(
    scenario: Scenario,
) -> None:
    scenario.flag("make_fails")
    scenario.flag("make_fails_after")
    scenario.set_code("live", 503)

    result = scenario.run()

    assert result.returncode != 0
    assert "NOT healthy" in result.stdout


def test_rejected_token_does_not_roll_back(scenario: Scenario) -> None:
    scenario.set_code("worker", 401)

    result = scenario.run()

    assert result.returncode != 0
    assert "Token rejected" in result.stdout
    assert "reset" not in scenario.calls()


def test_git_error_comparing_migrations_does_not_roll_back(
    scenario: Scenario,
) -> None:
    scenario.set_code("model", 503)
    scenario.flag("git_error")

    result = scenario.run()

    assert result.returncode != 0
    assert "reset" not in scenario.calls()
    assert "git could not compare" in result.stdout


@pytest.mark.parametrize(
    ("raw", "sent"),
    [
        ("tok=", "tok="),
        ("tok\r", "tok"),
        ('"tok"', "tok"),
        ("'tok'", "tok"),
        ("  tok  ", "tok"),
        ('a"b', 'a\\"b'),
        ("a\\b", "a\\\\b"),
        ("a=b=c==", "a=b=c=="),
    ],
)
def test_token_parsing_and_escaping(scenario: Scenario, raw: str, sent: str) -> None:
    scenario.write_env(f"API_PORT=8123\nAPI_TOKEN={raw}\n")

    result = scenario.run()

    assert result.returncode == 0
    stdin = (scenario.root / "curl.stdin.log").read_text().splitlines()
    assert stdin
    for line in stdin:
        assert line.endswith(f'header = "Authorization: Bearer {sent}"')
    assert "curl.log" not in result.stdout
    assert sent not in (scenario.root / "curl.log").read_text()


def test_last_value_wins_and_crlf_port(scenario: Scenario) -> None:
    scenario.write_env("API_PORT=1\r\nAPI_PORT=8123\r\nAPI_TOKEN=x\r\n")

    result = scenario.run()

    assert result.returncode == 0
    assert ":8123/" in (scenario.root / "curl.log").read_text()
