"""Static contract between the passive exporter and optional monitoring assets."""

import json
import re
from pathlib import Path

import yaml
from prometheus_client import REGISTRY

import server  # registers the service collectors


def test_monitoring_contract():
    assets = Path(__file__).resolve().parents[1] / "monitoring"
    board = json.loads((assets / "myaudi-dashboard.json").read_text(encoding="utf-8"))
    rules = yaml.safe_load((assets / "myaudi.rules.yml").read_text(encoding="utf-8"))
    alerts = rules["groups"][0]["rules"]
    assert len({rule["alert"] for rule in alerts}) == len(alerts) == 4
    assert len({panel["id"] for panel in board["panels"]}) == len(board["panels"]) == 8
    expressions = [rule["expr"] for rule in alerts]
    for panel in board["panels"]:
        assert panel["datasource"]["uid"] == "$source"
        expressions.extend(target["expr"] for target in panel["targets"])
    names = {family.name for family in REGISTRY.collect()}
    for expr in expressions:
        metrics = re.findall(r"\baudi_\w+", expr)
        assert metrics
        assert all(metric.removesuffix("_total") in names for metric in metrics)
