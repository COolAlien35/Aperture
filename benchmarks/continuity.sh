#!/usr/bin/env bash
# Runner-side coordination. No Docker socket or writable host mount in the probe.
set -euo pipefail
[[ "$COMPOSE_FILE" == integration/compose.yml:integration/benchmark-compose.yml:benchmarks/ledger-compose.yml:benchmarks/request-compose.yml && "$COMPOSE_PROJECT_NAME" =~ ^bench-[0-9]+-[0-9]+$ ]]
control=$(mktemp -d)
chmod 755 "$control"
output=.reports/benchmark
log="$output/continuity.jsonl"
timeout 220 docker compose run -T --rm --no-deps \
  -v "$PWD/benchmarks:/app/benchmarks:ro" -v "$control:/control:ro" \
  probe python -m benchmarks.scenarios continuity > "$log" &
probe_pid=$!

wait_for_signal() {
  local start=$SECONDS
  until grep -Fq "\"signal\": \"$1\"" "$log"; do
    kill -0 "$probe_pid"
    (( SECONDS - start < 60 )) || return 1
    sleep 0.2
  done
}

replace_replica() {
  local stage=$1 service=$2 started
  wait_for_signal "$stage"
  started=$(date +%s%3N)
  docker compose up --no-deps --no-build --force-recreate -d --wait --wait-timeout 40 "$service"
  printf '%s %d\n' "$stage" "$(( $(date +%s%3N) - started ))" >> "$output/readiness-ms.txt"
  touch "$control/$stage"
}

replace_replica replace-0 gateway
replace_replica replace-1 gateway-peer
wait_for_signal pause-relay
docker compose pause relay
trap 'docker compose unpause relay' EXIT
sleep 3
touch "$control/pause-relay"
wait_for_signal resume-relay
docker compose unpause relay
trap - EXIT
touch "$control/resume-relay"
wait "$probe_pid"
cat "$log"
