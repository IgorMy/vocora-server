#!/usr/bin/env bash
set -uo pipefail

previous="${1:-}"
if [ -z "$previous" ]; then
  echo "::error::Usage: post_deploy.sh <previous-commit>"
  exit 2
fi

env_file="${ENV_FILE:-.env}"
timeout="${POST_DEPLOY_TIMEOUT:-120}"
interval="${POST_DEPLOY_INTERVAL:-5}"

port=$(grep -E '^API_PORT=' "$env_file" | cut -d= -f2)
token=$(grep -E '^API_TOKEN=' "$env_file" | cut -d= -f2)
if [ -z "$port" ] || [ -z "$token" ]; then
  echo "::error::API_PORT or API_TOKEN missing in $env_file"
  exit 2
fi
echo "::add-mask::$token"

base="http://127.0.0.1:${port}/health"

status_of() {
  curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$1" || true
}

status_of_auth() {
  printf 'header = "Authorization: Bearer %s"\n' "$token" |
    curl -s -o /dev/null -w '%{http_code}' --max-time 10 -K - "$1" || true
}

check_all() {
  failed=""
  code=$(status_of "${base}/server/live")
  [ "$code" = "200" ] || failed="$failed server(${code:-none})"
  code=$(status_of_auth "${base}/worker")
  [ "$code" = "200" ] || failed="$failed worker(${code:-none})"
  code=$(status_of_auth "${base}/model")
  [ "$code" = "200" ] || failed="$failed model(${code:-none})"
  [ -z "$failed" ]
}

wait_healthy() {
  waited=0
  while true; do
    if check_all; then
      return 0
    fi
    if [ "$waited" -ge "$timeout" ]; then
      return 1
    fi
    sleep "$interval"
    waited=$((waited + interval))
  done
}

if wait_healthy; then
  echo "Health checks passed: server, worker and model respond 200"
  exit 0
fi

echo "::error::Health checks failed after ${timeout}s:${failed}"

if ! git diff --quiet "$previous" HEAD -- alembic/versions; then
  echo "::error::No rollback: the new version brings migrations, the human decides (previous commit: $previous)"
  exit 1
fi

echo "No migrations in the new version: rolling back to $previous"
if ! git reset --hard "$previous" || ! make up; then
  echo "::error::Rollback to $previous failed: the service may be down"
  exit 1
fi

if wait_healthy; then
  echo "::error::Rollback done to $previous: the previous version is healthy. Fix the bad commit with a new PR"
else
  echo "::error::Rollback done to $previous but the previous version is NOT healthy:${failed}"
fi
exit 1
