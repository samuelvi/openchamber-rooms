#!/usr/bin/env bash
set -euo pipefail

ROOMS_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
export ROOMS_ROOT
ENV_NAME="${ENV_NAME:-dev}"
case "$ENV_NAME" in
  dev)
    output="${ROOMS_OUTPUT_DIR:-$(mktemp -d)}"
    mkdir -p -- "$output"
    ROOMS_OUTPUT_DIR="$(cd -- "$output" && pwd -P)"
    export ROOMS_OUTPUT_DIR
    printf 'Package directory: %s\n' "$ROOMS_OUTPUT_DIR"
    ;;
  test) ;;
  *) echo "ENV_NAME must be dev or test" >&2; exit 1 ;;
esac
slug="$(printf '%s' "${PROJECT_NAME:-openchamber-rooms}" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/-/g; s/^-+|-+$//g')"
[[ -n "$slug" ]] || { echo "PROJECT_NAME must contain a letter or digit" >&2; exit 1; }
# The canonical checkout path distinguishes worktrees without requiring Git.
checkout_id="$(printf '%s' "$ROOMS_ROOT" | sha256sum | cut -c1-12)"
LOCAL_UID="$(id -u)"
LOCAL_GID="$(id -g)"
export LOCAL_UID LOCAL_GID
exec docker compose \
  -p "${slug}-${ENV_NAME}-${checkout_id}" \
  -f "${ROOMS_ROOT}/docker/${ENV_NAME}/docker-compose.yml" "$@"
