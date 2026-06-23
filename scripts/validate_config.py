#!/usr/bin/env python3
"""
InfraWatch Configuration Validator
==================================
Author: Hamza Shuja

Static analysis of the InfraWatch configuration set. Parses every alert
rule, the Prometheus scrape config, the AlertManager routing tree, the
Blackbox modules, and the Grafana dashboards, then reports an inventory
and a completeness check.

Unlike preflight.py (which validates the *host environment* before a run),
this script validates the *repository contents* and needs no Docker. It is
safe to run in CI to catch missing alert fields or malformed config before
they ever reach a running Prometheus.

Usage:
    python scripts/validate_config.py
    python scripts/validate_config.py --json
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from collections import Counter
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.stderr.write("PyYAML is required: pip install -r requirements.txt\n")
    sys.exit(2)

PROJECT_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_RULE_FIELDS = ("expr", "labels", "annotations")
REQUIRED_ANNOTATIONS = ("summary", "description")


def analyse_rules() -> tuple[dict, Counter, list[str], int]:
    """Return (per-file counts, severity counter, problems, total)."""
    files: dict[str, int] = {}
    severities: Counter = Counter()
    problems: list[str] = []
    total = 0

    for path in sorted(glob.glob(str(PROJECT_ROOT / "prometheus" / "rules" / "*.yml"))):
        doc = yaml.safe_load(open(path)) or {}
        count = 0
        for group in doc.get("groups", []):
            for rule in group.get("rules", []):
                if "alert" not in rule:
                    continue  # recording rule, not an alert
                count += 1
                total += 1
                name = rule.get("alert")
                severities[rule.get("labels", {}).get("severity", "MISSING")] += 1
                for field in REQUIRED_RULE_FIELDS:
                    if field not in rule:
                        problems.append(f"{name}: missing '{field}'")
                annotations = rule.get("annotations", {})
                for field in REQUIRED_ANNOTATIONS:
                    if field not in annotations:
                        problems.append(f"{name}: missing annotation '{field}'")
        files[os.path.basename(path)] = count

    return files, severities, problems, total


def main() -> int:
    parser = argparse.ArgumentParser(description="InfraWatch configuration validator")
    parser.add_argument("--json", action="store_true", dest="as_json",
                        help="Emit machine-readable JSON")
    args = parser.parse_args()

    files, severities, problems, total = analyse_rules()

    prom = yaml.safe_load(open(PROJECT_ROOT / "prometheus" / "prometheus.yml"))
    jobs = [j["job_name"] for j in prom["scrape_configs"]]

    am = yaml.safe_load(open(PROJECT_ROOT / "alertmanager" / "config.yml"))
    receivers = [r["name"] for r in am["receivers"]]
    inhibitions = am.get("inhibit_rules", [])
    child_routes = am["route"].get("routes", [])

    blackbox = yaml.safe_load(open(PROJECT_ROOT / "blackbox" / "config.yml"))
    modules = list(blackbox["modules"].keys())

    dashboards = {}
    for path in sorted(glob.glob(str(PROJECT_ROOT / "grafana" / "dashboards" / "*.json"))):
        d = json.load(open(path))
        dashboards[d.get("title", os.path.basename(path))] = len(d.get("panels", []))

    if args.as_json:
        print(json.dumps({
            "rules": {"per_file": files, "total": total,
                      "severities": dict(severities), "problems": problems},
            "scrape_jobs": jobs,
            "alertmanager": {"receivers": receivers,
                             "inhibitions": len(inhibitions),
                             "child_routes": len(child_routes)},
            "blackbox_modules": modules,
            "dashboards": dashboards,
        }, indent=2))
        return 0 if not problems else 1

    print("=" * 64)
    print("  InfraWatch Configuration Validation Report")
    print("=" * 64)

    print("\n[1] ALERT RULE INVENTORY")
    for name, count in files.items():
        print(f"    {name:24s} {count:3d} rules")
    print(f"    {'TOTAL':24s} {total:3d} rules")

    print("\n[2] SEVERITY DISTRIBUTION")
    for sev, count in sorted(severities.items()):
        print(f"    {sev:12s} {count:3d}")

    print("\n[3] RULE COMPLETENESS")
    print(f"    {total} rules checked, {len(problems)} field problems found")
    for problem in problems:
        print("    ! " + problem)
    if not problems:
        print("    All rules have required fields: PASS")

    print(f"\n[4] PROMETHEUS SCRAPE JOBS ({len(jobs)})")
    print("    " + ", ".join(jobs))

    print("\n[5] ALERTMANAGER ROUTING")
    print(f"    child routes : {len(child_routes)}")
    print(f"    receivers    : {len(receivers)} -> {', '.join(receivers)}")
    print(f"    inhibit rules: {len(inhibitions)}")

    print(f"\n[6] BLACKBOX PROBE MODULES ({len(modules)})")
    print("    " + ", ".join(modules))

    print("\n[7] GRAFANA DASHBOARDS")
    for title, panels in dashboards.items():
        print(f"    {title:40s} {panels:2d} panels")

    total_panels = sum(dashboards.values())
    print("\n" + "=" * 64)
    print(f"  RESULT: {total} rules across {len(files)} files | "
          f"{len(jobs)} scrape jobs | {len(inhibitions)} inhibitions | "
          f"{len(modules)} probe modules | {total_panels} dashboard panels")
    print(f"  Field completeness: {'PASS' if not problems else 'FAIL'}  "
          f"|  YAML/JSON parse: PASS")
    print("=" * 64)

    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
