"""Exercise the exact Grafana queries with promtool, without a running server."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

DASHBOARDS = Path(__file__).resolve().parents[1] / "monitoring/grafana/dashboards"


def inputs():
    series = []

    def add(metric, values, labels="", job="gateway"):
        selector = f'job="aperture-{job}"' + ("," + labels if labels else "")
        series.append({"series": f"{metric}{{{selector}}}", "values": values})

    node = 'instance="fixture"'
    add("node_cpu_seconds_total", "0+15x10", node + ',mode="idle"', "nodes")
    add("node_memory_MemAvailable_bytes", "25+0x10", node, "nodes")
    add("node_memory_MemTotal_bytes", "100+0x10", node, "nodes")
    for direction in ("receive", "transmit"):
        add(f"node_network_{direction}_bytes_total", "0+600x10", node + ',device="eth0"', "nodes")
    add("scrape_duration_seconds", "0.1+0x10")
    add("scrape_samples_scraped", "30+0x10")
    add("up", "1+0x10")
    add("aperture_active_streams", "3+0x10")
    provider = 'provider="anthropic",mode="stream"'
    for metric, labels in [
        ("requests", 'status="200"'), ("streams", 'outcome="success"'),
        ("cache", 'result="hit"'), ("provider_retries", provider),
        ("provider_calls", provider + ',outcome="429"'),
        ("provider_calls", provider + ',outcome="timeout"'),
    ]:
        add(f"aperture_{metric}_total", "0+60x10", labels)
    for metric in ("first_text", "request", "stream", "provider_response"):
        labels = provider + "," if metric == "provider_response" else ""
        for bound in ("1", "+Inf"):
            add(f"aperture_{metric}_seconds_bucket", "0+60x10", labels + f'le="{bound}"')

    # Kafka fails at minute six. The entire snapshot goes stale after minute eight.
    add("aperture_pipeline_snapshot_timestamp_seconds", "0+60x6 360+0x3", job="pipeline")
    add("aperture_kafka_snapshot_ok", "1+0x5 0+0x4", job="pipeline")
    add("aperture_ledger_snapshot_ok", "1+0x10", job="pipeline")
    for metric in ("quarantine_oldest_seconds", "quarantine_retained_offsets", "monthly_settled_usd", "holds", "holds_overdue", "holds_missing_evidence", "holds_oldest_seconds",
                   "outbox_pending", "outbox_oldest_seconds", "consumer_lag_offsets",
                   "consumer_max_partition_lag_offsets", "consumer_invalid_offsets"):
        add("aperture_" + metric, "7+0x10", job="pipeline")
    return series


def checks():
    for path in sorted(DASHBOARDS.glob("*.json")):
        for panel in json.loads(path.read_text())["panels"]:
            for target in panel["targets"]:
                expr = target["expr"]
                if panel["title"] == "Snapshot age":
                    for minute, age in (("5m", 0), ("9m", 180)):
                        yield dict(expr=expr, eval_time=minute, exp_samples=[dict(labels="{}", value=age)])
                    continue
                # The healthy fixtures populate every other target with positive values.
                yield dict(expr=f"max(({expr}) > bool 0)", eval_time="5m",
                           exp_samples=[dict(labels="{}", value=1)])
                if path.stem != "pipeline":
                    continue
                yield dict(expr=expr, eval_time="9m", exp_samples=[])
                if "aperture_consumer_" in expr or "aperture_quarantine_" in expr:
                    yield dict(expr=expr, eval_time="6m", exp_samples=[])
                if "aperture_monthly" in expr or "aperture_holds" in expr or "aperture_outbox" in expr:
                    yield dict(expr=expr, eval_time="6m", exp_samples=[dict(labels="{}", value=7)])


if __name__ == "__main__":
    cases = list(checks())
    if not cases:
        raise SystemExit("Missing dashboard queries")
    suite = {"evaluation_interval": "1m", "tests": [
        dict(interval="1m", input_series=inputs(), promql_expr_test=cases)]}
    with tempfile.TemporaryDirectory() as directory:
        fixture = Path(directory) / "dashboard.test.yml"
        fixture.write_text(yaml.safe_dump(suite, sort_keys=False))
        subprocess.run([sys.argv[1], "test", "rules", str(fixture)], check=True)
    print(f"Passed {len(cases)} dashboard query checks")
