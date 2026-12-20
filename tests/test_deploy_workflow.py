import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = (ROOT / ".github" / "workflows" / "deploy-main.yml").read_text()
SCRIPT = (ROOT / ".github" / "scripts" / "post_deploy.sh").read_text()


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True
    ).stdout.strip()


def _commit(repo: Path, name: str) -> str:
    _ = (repo / name).write_text(name)
    _ = _git(repo, "add", name)
    _ = _git(repo, "commit", "-m", name)
    return _git(repo, "rev-parse", "HEAD")


def test_next_deploy_fast_forwards_after_rollback(tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _ = _git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    dev = tmp_path / "dev"
    _ = _git(tmp_path, "clone", str(origin), str(dev))
    _ = _git(dev, "checkout", "-b", "main")
    commit_a = _commit(dev, "a")
    _ = _git(dev, "push", "origin", "main")

    server = tmp_path / "server"
    _ = _git(tmp_path, "clone", "-b", "main", str(origin), str(server))

    # Deploy of B (bad): same steps as deploy-main.yml
    commit_b = _commit(dev, "b")
    _ = _git(dev, "push", "origin", "main")
    previous = _git(server, "rev-parse", "HEAD")
    _ = _git(server, "fetch", "origin", "main")
    _ = _git(server, "merge", "--ff-only", commit_b)
    assert previous == commit_a

    # Rollback done by post_deploy.sh
    _ = _git(server, "reset", "--hard", previous)
    assert _git(server, "rev-parse", "HEAD") == commit_a
    assert _git(server, "branch", "--show-current") == "main"

    # Fix PR C on top of B, next deploy
    commit_c = _commit(dev, "c")
    _ = _git(dev, "push", "origin", "main")
    _ = _git(server, "fetch", "origin", "main")
    _ = _git(server, "merge", "--ff-only", commit_c)

    assert _git(server, "rev-parse", "HEAD") == commit_c
    assert _git(server, "status", "--porcelain", "--untracked-files=no") == ""


def test_workflow_saves_previous_commit_before_updating() -> None:
    save = WORKFLOW.index("previous=$(git rev-parse HEAD)")
    merge = WORKFLOW.index('git merge --ff-only "$GITHUB_SHA"')
    assert save < merge
    assert "id: update" in WORKFLOW


def test_workflow_passes_previous_to_script() -> None:
    assert "PREVIOUS_COMMIT: ${{ steps.update.outputs.previous }}" in WORKFLOW
    assert 'bash .github/scripts/post_deploy.sh "$PREVIOUS_COMMIT"' in WORKFLOW


def test_health_step_is_not_masked_and_fails_with_script() -> None:
    step = WORKFLOW.split("name: Build, health checks and rollback")[1].split(
        "- name:"
    )[0]
    assert "continue-on-error" not in step
    assert "|| true" not in step
    assert "if:" not in step
    assert "post_deploy.sh" in step


def test_workflow_never_prints_token() -> None:
    assert "API_TOKEN" not in WORKFLOW
    assert "set -x" not in WORKFLOW
    assert "set -x" not in SCRIPT
    assert "echo" not in "".join(
        line for line in SCRIPT.splitlines() if "$token" in line and "mask" not in line
    )


def test_script_is_executed_with_strict_bash() -> None:
    assert "set -uo pipefail" in SCRIPT
    assert SCRIPT.splitlines()[0] == "#!/usr/bin/env bash"


def test_make_up_runs_only_inside_the_script() -> None:
    assert "make up" not in WORKFLOW
    assert "make up" in SCRIPT
