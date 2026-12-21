#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
checkout="$(printf %s "$root" | sha256sum | cut -c1-12)"
project="rooms-web-${checkout}"
compose() {
  docker compose -p "$project" -f "$root/docker/test/web/compose.yml" "$@"
}
up() {
  compose up -d --wait --wait-timeout 150 --build --quiet-build || {
    compose logs --tail 20 web
    return 1
  }
}
case "$1" in
  test-web)
    project="${project}-run-$$-${RANDOM}"
    trap 'compose down' EXIT
    up
    artifacts="$(mktemp -d)"
    printf 'Screenshots: %s\n' "$artifacts"
    result=0
    compose exec -T web node docker/test/web/suite.mjs || result=$?
    compose cp web:/tmp/evidence/. "$artifacts"
    exit "$result"
    ;;
  test-web-up)
    up
    printf 'Owner: http://%s\nMember: http://%s\n' "$(compose port web 3101)" "$(compose port web 3102)"
    ;;
  test-web-access)
    for port in 3101 3102; do
      printf 'http://%s\n' "$(compose port web "$port")"
      compose exec -T web cat "/run/web-$port"
      printf '\n'
    done
    ;;
  test-web-down) compose down ;;
  *) exit 2 ;;
esac
