#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

project=${APERTURE_DEMO_PROJECT:-aperture-demo}
keys=${APERTURE_DEMO_KEYS:-.reports/demo/keys.json}
case "$project" in
  aperture-demo|aperture-demo-*) ;;
  *) printf 'Expected an aperture-demo project name\n' >&2; exit 2 ;;
esac
compose=(docker compose --env-file /dev/null --project-name "$project"
  --file integration/compose.yml --file integration/demo-compose.yml)

case "${1:-}" in
  up)
    test -f dashboard/dist/index.html
    "${compose[@]}" config --quiet
    "${compose[@]}" build gateway
    "${compose[@]}" up -d --wait --wait-timeout 150 redis kafka dynamo mock
    "${compose[@]}" run --rm -T --no-deps probe python -m probe init
    "${compose[@]}" up -d --no-build --wait --wait-timeout 90 gateway relay consumer dashboard
    if [[ ! -s "$keys" ]]; then
      umask 077
      mkdir -p "$(dirname "$keys")"
      temporary=$(mktemp "$keys.XXXXXX")
      trap 'unlink "$temporary"' EXIT
      "${compose[@]}" run --rm -T --no-deps probe python -m demo_seed > "$temporary"
      mv "$temporary" "$keys"
      trap - EXIT
    fi
    printf 'Dashboard http://%s\n' "$("${compose[@]}" port dashboard 8080)"
    printf 'Demo credentials are in %s\n' "$keys"
    ;;
  down)
    "${compose[@]}" down --volumes --remove-orphans --timeout 15
    if [[ -f "$keys" ]]; then unlink "$keys"; fi
    ;;
  url)
    printf 'http://%s\n' "$("${compose[@]}" port dashboard 8080)"
    ;;
  smoke)
    .venv/bin/python -m scripts.demo_sdk "http://$("${compose[@]}" port dashboard 8080)" "$keys"
    ;;
  *)
    printf 'Usage: bash integration/demo.sh {up|down|url|smoke}\n' >&2
    exit 2
    ;;
esac
