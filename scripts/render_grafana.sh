#!/usr/bin/env bash
# Hosted runner only. No external telemetry or credentials.
set -euo pipefail
work=$(mktemp -d)
trap 'for pid in ${grafana_pid:-} ${prom_pid:-}; do kill "$pid" 2>/dev/null || true; done; wait' EXIT
curl -fsSL --retry 3 https://dl.grafana.com/oss/release/grafana-12.3.1.linux-amd64.tar.gz -o "$work/grafana.tar.gz"
echo "75d03b5ac2dc7b009625869355225d73e5b29866efbd999479bdd24429a695db  $work/grafana.tar.gz" | sha256sum -c -
tar -C "$work" --strip-components=1 -xzf "$work/grafana.tar.gz"
tar -C "$work" --strip-components=1 -xzf "$RUNNER_TEMP/prometheus.tar.gz" prometheus-3.5.0.linux-amd64/prometheus
# Backfill a healthy five-minute interval from the PromQL test series.
.venv/bin/python - <<'PY' > "$work/healthy.om"
import time
from scripts.test_dashboard_queries import inputs
start = int(time.time()) - 360
for series in inputs():
    value, step = series["values"].split(" ")[0].split("x")[0].split("+")
    for minute in range(6):
        timestamp = start + minute * 60
        sample = float(value) + float(step) * minute
        if "snapshot_timestamp_seconds" in series["series"]:
            sample = timestamp
        print(series["series"], sample, timestamp)
print("# EOF")
PY
"$RUNNER_TEMP/promtool" tsdb create-blocks-from openmetrics "$work/healthy.om" "$work/db"
echo 'scrape_configs: []' > "$work/prom.yml"
"$work/prometheus" --config.file="$work/prom.yml" --storage.tsdb.path="$work/db" --web.listen-address=127.0.0.1:19090 &
prom_pid=$!
mkdir -p "$work/provisioning"/{dashboards,datasources,plugins,alerting} .reports/grafana
sed "s|/var/lib/grafana/dashboards/aperture|$PWD/monitoring/grafana/dashboards|" monitoring/grafana/aperture.yml > "$work/provisioning/dashboards/aperture.yml"
cat > "$work/provisioning/datasources/prom.yml" <<'YAML'
apiVersion: 1
datasources:
  - name: Fixture
    uid: fixture
    type: prometheus
    access: proxy
    url: http://127.0.0.1:19090
    isDefault: true
YAML
GF_PATHS_PROVISIONING="$work/provisioning" GF_PATHS_DATA="$work/data" \
GF_SERVER_HTTP_ADDR=127.0.0.1 GF_SERVER_HTTP_PORT=13000 GF_AUTH_ANONYMOUS_ENABLED=true \
GF_SECURITY_ADMIN_PASSWORD="$(openssl rand -hex 24)" GF_ANALYTICS_REPORTING_ENABLED=false \
GF_PLUGINS_PREINSTALL_DISABLED=true GF_LOG_LEVEL=warn \
"$work/bin/grafana" server --homepath "$work" &
grafana_pid=$!
curl -fsS --retry 25 --retry-delay 1 --retry-connrefused http://127.0.0.1:13000/api/health
node dashboard/render-grafana.mjs
