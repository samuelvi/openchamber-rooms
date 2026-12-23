#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
checkout="$(printf %s "$root" | sha256sum | cut -c1-12)"
project="rooms-web-${checkout}"
export ROOMS_DEV_DEMO=0
export ROOMS_TEST_TRANSFER=0
if [[ "$1" == dev-demo-* ]]; then
  project="${project}-demo"
  ROOMS_DEV_DEMO=1
fi
compose() {
  docker compose -p "$project" -f "$root/docker/test/web/compose.yml" "$@"
}
up() {
  local worker
  compose up -d --wait --wait-timeout 150 --build --quiet-build || {
    compose logs --tail 20 web agent-a agent-b
    return 1
  }
  for worker in agent-a agent-b; do
    if [[ "$(docker inspect --format '{{.HostConfig.NetworkMode}}' "$(compose ps -q "$worker")")" != none ]]; then
      echo "Expected network isolation for $worker" >&2
      return 1
    fi
  done
}
case "$1" in
  test-web)
    project="${project}-run-$$-${RANDOM}"
    ROOMS_TEST_TRANSFER=1
    trap 'compose down --volumes' EXIT
    up
    compose logs web | grep 'Transfer:'
    artifacts="$(mktemp -d)"
    printf 'Screenshots: %s\n' "$artifacts"
    result=0
    compose exec -T web node docker/test/web/suite.mjs || result=$?
    compose cp web:/tmp/evidence/. "$artifacts"
    exit "$result"
    ;;
  test-web-up|dev-demo-up)
    up
    if [[ "$1" == dev-demo-up ]]; then
      compose exec -T --user room1 web python3 docker/test/web/seed.py
    fi
    printf 'Owner: http://%s\n' "$(compose port web 3101)"
    for port in 3102 3103 3104 3105; do
      printf 'user%d: http://%s\n' "$((port - 3101))" "$(compose port web "$port")"
    done
    ;;
  test-web-access|dev-demo-access)
    for port in 3101 3102 3103 3104 3105; do
      printf 'http://%s\n' "$(compose port web "$port")"
      compose exec -T web cat "/run/web-$port"
      printf '\n'
    done
    ;;
  test-web-down|dev-demo-down) compose down --volumes ;;
  *) exit 2 ;;
esac
