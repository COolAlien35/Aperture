"""Validate dashboard layout and cross-check selectors with gateway instrumentation."""
import json
import re

import pytest
import yaml

from gateway.observability import registry
from scripts.test_dashboard_queries import DASHBOARDS


@pytest.mark.parametrize("name", ["gateway", "providers", "pipeline", "infrastructure"])
def test_dashboard(name):
    doc = json.loads((DASHBOARDS / f"{name}.json").read_text())
    assert doc["uid"] == "aperture-" + name
    variable, = doc["templating"]["list"]
    assert variable["type"] == "datasource" and variable["query"] == "prometheus"
    source = {"type": "prometheus", "uid": "${" + variable["name"] + "}"}
    suffix = {"counter": "_total", "histogram": "_bucket", "gauge": ""}
    metrics = {metric.name + suffix[metric.type] for metric in registry.collect()} | {"up", "scrape_duration_seconds", "scrape_samples_scraped"}
    occupied = set()
    assert len({p["id"] for p in doc["panels"]}) == len(doc["panels"]) > 0
    for panel in doc["panels"]:
        grid = panel["gridPos"]
        cells = {(x, y) for x in range(grid["x"], grid["x"] + grid["w"])
                 for y in range(grid["y"], grid["y"] + grid["h"])}
        assert cells and not cells & occupied
        assert all(0 <= x < 24 and y >= 0 for x, y in cells)
        occupied.update(cells)
        assert panel["datasource"] == source
        assert len({t["refId"] for t in panel["targets"]}) == len(panel["targets"]) > 0
        for target in panel["targets"]:
            assert target["datasource"] == source
            assert target["instant"] == (panel["type"] == "stat")
            assert target["range"] != target["instant"]
            selectors = re.findall(r'(\w+)\{job="aperture-(\w+)"', target["expr"])
            assert selectors
            for metric, job in selectors:
                if name == "pipeline":
                    assert job == "pipeline"
                elif name == "infrastructure":
                    assert job == "nodes" and metric.startswith("node_")
                else:
                    assert job == "gateway" and metric in metrics


def test_file_provider():
    provider, = yaml.safe_load((DASHBOARDS.parent / "aperture.yml").read_text())["providers"]
    assert provider["type"] == "file"
    assert provider["options"]["path"] == "/var/lib/grafana/dashboards/aperture"
