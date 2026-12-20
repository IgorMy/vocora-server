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

read_env() {
  local value
  value=$(grep -E "^$1=" "$env_file" | tail -n1 | cut -d= -f2- | tr -d '\r')
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  case "$value" in
    \"*\") value="${value#\"}"; value="${value%\"}" ;;
    \'*\') value="${value#\'}"; value="${value%\'}" ;;
  esac
  printf '%s' "$value"
}

port=$(read_env API_PORT)
token=$(read_env API_TOKEN)
if [ -z "$port" ] || [ -z "$token" ]; then
  echo "::error::API_PORT or API_TOKEN missing in $env_file"
  exit 2
fi
echo "::add-mask::$token"
escaped_token=$(printf '%s' "$token" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')

base="http://127.0.0.1:${port}/health"

status_of() {
  curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$1" || true
}

status_of_auth() {
  printf 'header = "Authorization: Bearer %s"\n' "$escaped_token" |
    curl -s -o /dev/null -w '%{http_code}' --max-time 10 -K - "$1" || true
}

check_all() {
  failed=""
  rejected=0
  code=$(status_of "${base}/server/live")
  [ "$code" = "200" ] || failed="$failed server(${code:-none})"
  code=$(status_of_auth "${base}/worker")
  [ "$code" = "200" ] || failed="$failed worker(${code:-none})"
  [ "$code" != "401" ] || rejected=1
  code=$(status_of_auth "${base}/model")
  [ "$code" = "200" ] || failed="$failed model(${code:-none})"
  [ "$code" != "401" ] || rejected=1
  [ -z "$failed" ]
}

wait_healthy() {
  waited=0
  while true; do
    if check_all; then
      return 0
    fi
    if [ "$rejected" -eq 1 ]; then
      return 2
    fi
    if [ "$waited" -ge "$timeout" ]; then
      return 1
    fi
    sleep "$interval"
    waited=$((waited + interval))
  done
}

state=0
if make up; then
  wait_healthy
  state=$?
else
  state=1
  failed=" make up failed"
fi

if [ "$state" -eq 0 ]; then
  echo "Health checks passed: server, worker and model respond 200"
  exit 0
fi

if [ "$state" -eq 2 ]; then
  echo "::error::Token rejected (401) by the API:${failed}. No rollback: check API_TOKEN in the server's .env"
  exit 1
fi

echo "::error::Deploy failed after ${timeout}s:${failed}"

git diff --quiet "$previous" HEAD -- alembic/versions
diff_status=$?
if [ "$diff_status" -eq 1 ]; then
  echo "::error::No rollback: the new version brings migrations, the human decides (previous commit: $previous)"
  exit 1
fi
if [ "$diff_status" -gt 1 ]; then
  echo "::error::No rollback: git could not compare migrations with $previous, the human decides"
  exit 1
fi

echo "No migrations in the new version: rolling back to $previous"
if ! git reset --hard "$previous"; then
  echo "::error::Rollback to $previous failed (git reset): the service may be down"
  exit 1
fi

if make up; then
  wait_healthy
  state=$?
else
  failed=" make up failed"
  wait_healthy
  state=$?
  failed=" make up failed;$failed"
fi

if [ "$state" -eq 0 ]; then
  echo "::error::Rollback done to $previous: the previous version is healthy. Fix the bad commit with a new PR"
else
  echo "::error::Rollback done to $previous but the previous version is NOT healthy:${failed}"
fi
exit 1
