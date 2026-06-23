#!/usr/bin/env python3
"""
InfraWatch Pre-flight Checker
==============================
Author: Hamza Shuja

Validates the host environment before starting the InfraWatch stack.
Checks Docker availability, required port availability, disk space,
and configuration file integrity.

Usage:
    python scripts/preflight.py
    python scripts/preflight.py --strict    # exit non-zero on warnings too
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import yaml
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Literal, Optional

# ── Logging ──────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────────────

PROJECT_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_PORTS: list[dict] = [
    {"port": 9090, "name": "Prometheus"},
    {"port": 3000,  "name": "Grafana"},
    {"port": 9093, "name": "AlertManager"},
    {"port": 9100, "name": "Node Exporter"},
    {"port": 8080, "name": "cAdvisor"},
    {"port": 9115, "name": "Blackbox Exporter"},
]

REQUIRED_FILES: list[Path] = [
    PROJECT_ROOT / "docker-compose.yml",
    PROJECT_ROOT / ".env",
    PROJECT_ROOT / "prometheus" / "prometheus.yml",
    PROJECT_ROOT / "prometheus" / "rules" / "host_alerts.yml",
    PROJECT_ROOT / "prometheus" / "rules" / "container_alerts.yml",
    PROJECT_ROOT / "prometheus" / "rules" / "network_alerts.yml",
    PROJECT_ROOT / "prometheus" / "rules" / "service_alerts.yml",
    PROJECT_ROOT / "alertmanager" / "config.yml",
    PROJECT_ROOT / "blackbox" / "config.yml",
    PROJECT_ROOT / "grafana" / "provisioning" / "datasources" / "prometheus.yml",
    PROJECT_ROOT / "grafana" / "provisioning" / "dashboards" / "dashboard.yml",
    PROJECT_ROOT / "grafana" / "dashboards" / "infrastructure_health.json",
    PROJECT_ROOT / "grafana" / "dashboards" / "container_monitoring.json",
    PROJECT_ROOT / "grafana" / "dashboards" / "network_connectivity.json",
]

MIN_DISK_GB = 5.0
MIN_MEMORY_GB = 2.0
DOCKER_MIN_VERSION = (20, 10)


# ── Result Model ─────────────────────────────────────────────────────────────

Status = Literal["PASS", "WARN", "FAIL"]


@dataclass
class CheckResult:
    """Holds the outcome of a single pre-flight check."""

    name: str
    status: Status
    message: str
    detail: Optional[str] = None


@dataclass
class Report:
    """Aggregates all check results for final output."""

    results: List[CheckResult] = field(default_factory=list)

    def add(self, result: CheckResult) -> None:
        """Append a result and log it immediately."""
        self.results.append(result)
        icon = {"PASS": "✓", "WARN": "⚠", "FAIL": "✗"}[result.status]
        line = f"  [{icon}] {result.name}: {result.message}"
        if result.status == "PASS":
            log.info(line)
        elif result.status == "WARN":
            log.warning(line)
        else:
            log.error(line)
        if result.detail:
            log.info(f"        → {result.detail}")

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.status == "PASS")

    @property
    def warned(self) -> int:
        return sum(1 for r in self.results if r.status == "WARN")

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if r.status == "FAIL")

    def ok(self, strict: bool = False) -> bool:
        """Return True if no failures (and no warnings in strict mode)."""
        if self.failed > 0:
            return False
        if strict and self.warned > 0:
            return False
        return True


# ── Check Implementations ────────────────────────────────────────────────────

def check_docker_installed(report: Report) -> None:
    """Verify Docker CLI and daemon are accessible."""
    docker_path = shutil.which("docker")
    if not docker_path:
        report.add(CheckResult(
            name="Docker CLI",
            status="FAIL",
            message="docker binary not found in PATH",
            detail="Install Docker Desktop (Windows/macOS) or Docker Engine (Linux).",
        ))
        return

    try:
        result = subprocess.run(
            ["docker", "version", "--format", "{{json .}}"],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode != 0:
            report.add(CheckResult(
                name="Docker daemon",
                status="FAIL",
                message="Docker daemon is not running or not accessible",
                detail=result.stderr.strip() or "Start Docker Desktop or run: sudo systemctl start docker",
            ))
            return

        version_data = json.loads(result.stdout)
        client_version = version_data.get("Client", {}).get("Version", "unknown")
        server_version = version_data.get("Server", {}).get("Engine", {}).get("Version", "unknown")

        # Parse and validate minimum version
        try:
            major, minor = (int(x) for x in server_version.split(".")[:2])
            if (major, minor) < DOCKER_MIN_VERSION:
                report.add(CheckResult(
                    name="Docker version",
                    status="WARN",
                    message=f"Docker {server_version} is older than recommended {'.'.join(map(str, DOCKER_MIN_VERSION))}",
                ))
            else:
                report.add(CheckResult(
                    name="Docker",
                    status="PASS",
                    message=f"Engine {server_version}, Client {client_version}",
                ))
        except (ValueError, IndexError):
            report.add(CheckResult(
                name="Docker",
                status="PASS",
                message=f"Engine {server_version} (version parse skipped)",
            ))

    except subprocess.TimeoutExpired:
        report.add(CheckResult(
            name="Docker daemon",
            status="FAIL",
            message="docker version command timed out — daemon may be unresponsive",
        ))
    except json.JSONDecodeError:
        report.add(CheckResult(
            name="Docker",
            status="WARN",
            message="Docker version output was not JSON — version check skipped",
        ))


def check_docker_compose(report: Report) -> None:
    """Verify docker compose v2 plugin is available."""
    # Skip cleanly if the docker binary is absent — check_docker_installed()
    # has already reported the missing CLI, so there is no daemon to query.
    if shutil.which("docker") is None:
        report.add(CheckResult(
            name="Docker Compose v2",
            status="FAIL",
            message="docker binary not found — cannot check compose plugin",
            detail="Install Docker first, then re-run the pre-flight check.",
        ))
        return

    try:
        result = subprocess.run(
            ["docker", "compose", "version"],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0:
            version_line = result.stdout.strip()
            report.add(CheckResult(
                name="Docker Compose v2",
                status="PASS",
                message=version_line,
            ))
        else:
            report.add(CheckResult(
                name="Docker Compose v2",
                status="FAIL",
                message="docker compose plugin not found",
                detail="Install docker-compose-plugin: sudo apt install docker-compose-plugin",
            ))
    except subprocess.TimeoutExpired:
        report.add(CheckResult(
            name="Docker Compose v2",
            status="FAIL",
            message="Command timed out",
        ))
    except FileNotFoundError:
        report.add(CheckResult(
            name="Docker Compose v2",
            status="FAIL",
            message="docker binary disappeared during check",
            detail="Install Docker, then re-run the pre-flight check.",
        ))


def check_ports(report: Report) -> None:
    """Check that required ports are not already in use."""
    for entry in REQUIRED_PORTS:
        port = entry["port"]
        name = entry["name"]
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(1)
            result = sock.connect_ex(("127.0.0.1", port))
            if result == 0:
                report.add(CheckResult(
                    name=f"Port {port} ({name})",
                    status="WARN",
                    message=f"Port {port} is already in use",
                    detail=f"Something is already listening on port {port}. "
                           f"The {name} container may conflict or be already running.",
                ))
            else:
                report.add(CheckResult(
                    name=f"Port {port} ({name})",
                    status="PASS",
                    message="Available",
                ))


def check_disk_space(report: Report) -> None:
    """Verify sufficient disk space exists for Docker volumes and images."""
    try:
        stat = shutil.disk_usage(PROJECT_ROOT)
        free_gb = stat.free / (1024 ** 3)
        total_gb = stat.total / (1024 ** 3)
        used_pct = (stat.used / stat.total) * 100

        if free_gb < MIN_DISK_GB:
            report.add(CheckResult(
                name="Disk space",
                status="FAIL",
                message=f"Only {free_gb:.1f} GB free (minimum {MIN_DISK_GB} GB required)",
                detail=f"Total: {total_gb:.1f} GB, Used: {used_pct:.0f}%",
            ))
        elif free_gb < MIN_DISK_GB * 2:
            report.add(CheckResult(
                name="Disk space",
                status="WARN",
                message=f"{free_gb:.1f} GB free — low, recommend at least {MIN_DISK_GB * 2:.0f} GB",
            ))
        else:
            report.add(CheckResult(
                name="Disk space",
                status="PASS",
                message=f"{free_gb:.1f} GB free of {total_gb:.1f} GB ({used_pct:.0f}% used)",
            ))
    except OSError as exc:
        report.add(CheckResult(
            name="Disk space",
            status="WARN",
            message=f"Could not check disk space: {exc}",
        ))


def check_required_files(report: Report) -> None:
    """Confirm all required configuration files are present."""
    missing: list[str] = []
    for path in REQUIRED_FILES:
        if not path.exists():
            missing.append(str(path.relative_to(PROJECT_ROOT)))

    if missing:
        report.add(CheckResult(
            name="Required files",
            status="FAIL",
            message=f"{len(missing)} required file(s) missing",
            detail=", ".join(missing),
        ))
    else:
        report.add(CheckResult(
            name="Required files",
            status="PASS",
            message=f"All {len(REQUIRED_FILES)} required files present",
        ))


def check_yaml_syntax(report: Report) -> None:
    """Parse all YAML configuration files to catch syntax errors."""
    yaml_files = [
        PROJECT_ROOT / "prometheus" / "prometheus.yml",
        PROJECT_ROOT / "prometheus" / "rules" / "host_alerts.yml",
        PROJECT_ROOT / "prometheus" / "rules" / "container_alerts.yml",
        PROJECT_ROOT / "prometheus" / "rules" / "network_alerts.yml",
        PROJECT_ROOT / "prometheus" / "rules" / "service_alerts.yml",
        PROJECT_ROOT / "alertmanager" / "config.yml",
        PROJECT_ROOT / "blackbox" / "config.yml",
        PROJECT_ROOT / "grafana" / "provisioning" / "datasources" / "prometheus.yml",
        PROJECT_ROOT / "grafana" / "provisioning" / "dashboards" / "dashboard.yml",
    ]

    errors: list[str] = []
    for path in yaml_files:
        if not path.exists():
            continue
        try:
            with path.open() as fh:
                yaml.safe_load(fh)
        except yaml.YAMLError as exc:
            errors.append(f"{path.name}: {exc}")

    if errors:
        report.add(CheckResult(
            name="YAML syntax",
            status="FAIL",
            message=f"{len(errors)} YAML file(s) have syntax errors",
            detail="; ".join(errors),
        ))
    else:
        report.add(CheckResult(
            name="YAML syntax",
            status="PASS",
            message=f"All {len(yaml_files)} YAML files are valid",
        ))


def check_json_syntax(report: Report) -> None:
    """Parse all Grafana dashboard JSON files."""
    json_files = list((PROJECT_ROOT / "grafana" / "dashboards").glob("*.json"))
    errors: list[str] = []

    for path in json_files:
        try:
            with path.open() as fh:
                json.load(fh)
        except json.JSONDecodeError as exc:
            errors.append(f"{path.name}: {exc}")

    if errors:
        report.add(CheckResult(
            name="JSON syntax (dashboards)",
            status="FAIL",
            message=f"{len(errors)} dashboard JSON file(s) have syntax errors",
            detail="; ".join(errors),
        ))
    elif json_files:
        report.add(CheckResult(
            name="JSON syntax (dashboards)",
            status="PASS",
            message=f"All {len(json_files)} dashboard files are valid JSON",
        ))
    else:
        report.add(CheckResult(
            name="JSON syntax (dashboards)",
            status="WARN",
            message="No dashboard JSON files found in grafana/dashboards/",
        ))


def check_env_file(report: Report) -> None:
    """Check .env file exists and contains required keys."""
    env_path = PROJECT_ROOT / ".env"
    if not env_path.exists():
        report.add(CheckResult(
            name=".env file",
            status="FAIL",
            message=".env not found — copy .env.example to .env and configure it",
        ))
        return

    required_keys = [
        "GRAFANA_ADMIN_USER",
        "GRAFANA_ADMIN_PASSWORD",
        "PROMETHEUS_PORT",
        "GRAFANA_PORT",
    ]
    present_keys: set[str] = set()
    with env_path.open() as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key = line.split("=", 1)[0].strip()
                present_keys.add(key)

    missing_keys = [k for k in required_keys if k not in present_keys]
    if missing_keys:
        report.add(CheckResult(
            name=".env file",
            status="WARN",
            message=f"Missing keys: {', '.join(missing_keys)}",
            detail="Defaults will be used. Edit .env to customise.",
        ))
    else:
        report.add(CheckResult(
            name=".env file",
            status="PASS",
            message="Present with all required keys",
        ))


# ── Main ─────────────────────────────────────────────────────────────────────

def main() -> int:
    """Run all pre-flight checks and print a summary."""
    parser = argparse.ArgumentParser(
        description="InfraWatch pre-flight environment checker",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings as failures (exit code 1 if any warnings found)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Output results as JSON instead of human-readable text",
    )
    args = parser.parse_args()

    log.info("")
    log.info("=" * 54)
    log.info("  InfraWatch Pre-flight Checker")
    log.info("=" * 54)
    log.info("")

    report = Report()

    log.info("Docker:")
    check_docker_installed(report)
    check_docker_compose(report)

    log.info("\nNetwork Ports:")
    check_ports(report)

    log.info("\nResources:")
    check_disk_space(report)

    log.info("\nConfiguration:")
    check_required_files(report)
    check_env_file(report)
    check_yaml_syntax(report)
    check_json_syntax(report)

    log.info("")
    log.info("=" * 54)
    log.info(
        f"  Results: {report.passed} passed  "
        f"{report.warned} warnings  "
        f"{report.failed} failed"
    )
    log.info("=" * 54)
    log.info("")

    if args.json_output:
        output = {
            "passed": report.passed,
            "warnings": report.warned,
            "failed": report.failed,
            "checks": [
                {
                    "name": r.name,
                    "status": r.status,
                    "message": r.message,
                    "detail": r.detail,
                }
                for r in report.results
            ],
        }
        print(json.dumps(output, indent=2))

    if report.ok(strict=args.strict):
        log.info("✓ All checks passed — ready to run: docker compose up -d")
        log.info("")
        return 0
    else:
        log.error("✗ One or more checks failed. Resolve the issues above before starting InfraWatch.")
        log.error("")
        return 1


if __name__ == "__main__":
    sys.exit(main())
