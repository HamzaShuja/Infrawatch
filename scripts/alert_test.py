#!/usr/bin/env python3
"""
InfraWatch Alert Pipeline Tester
===================================
Author: Hamza Shuja

Fires a test alert directly into AlertManager to verify that the full
alert pipeline — from AlertManager through to your configured notification
channel (email, Slack) — is working correctly.

Usage:
    python scripts/alert_test.py
    python scripts/alert_test.py --alertmanager http://localhost:9093
    python scripts/alert_test.py --severity critical --name MyTestAlert
    python scripts/alert_test.py --resolve   # resolve the test alert
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Optional

# ── Logging ──────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _http_request(
    url: str,
    method: str = "GET",
    data: Optional[bytes] = None,
    headers: Optional[dict[str, str]] = None,
    timeout: int = 10,
) -> tuple[int, str]:
    """Perform a simple HTTP request without third-party dependencies."""
    req = urllib.request.Request(url, data=data, method=method)
    if headers:
        for key, value in headers.items():
            req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")
    except urllib.error.URLError as exc:
        raise ConnectionError(f"Cannot reach {url}: {exc.reason}") from exc


def _iso8601_now(offset_seconds: int = 0) -> str:
    """Return an ISO 8601 timestamp with timezone, optionally offset."""
    dt = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# ── AlertManager Client ──────────────────────────────────────────────────────

class AlertManagerClient:
    """Thin wrapper around the AlertManager v2 REST API."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def health(self) -> bool:
        """Return True if AlertManager responds to the health endpoint."""
        try:
            status, _ = _http_request(f"{self.base_url}/-/healthy", timeout=5)
            return status == 200
        except ConnectionError:
            return False

    def post_alerts(self, alerts: list[dict]) -> tuple[int, str]:
        """POST a list of alerts to AlertManager."""
        payload = json.dumps(alerts).encode("utf-8")
        return _http_request(
            f"{self.base_url}/api/v2/alerts",
            method="POST",
            data=payload,
            headers={"Content-Type": "application/json"},
        )

    def get_alerts(self) -> list[dict]:
        """Retrieve currently active alerts from AlertManager."""
        status, body = _http_request(f"{self.base_url}/api/v2/alerts")
        if status != 200:
            raise RuntimeError(f"AlertManager returned {status}: {body}")
        return json.loads(body)

    def get_silences(self) -> list[dict]:
        """Retrieve active silences from AlertManager."""
        status, body = _http_request(f"{self.base_url}/api/v2/silences")
        if status != 200:
            raise RuntimeError(f"AlertManager returned {status}: {body}")
        return json.loads(body)


# ── Alert Builders ───────────────────────────────────────────────────────────

def build_test_alert(
    alert_name: str,
    severity: str,
    instance: str,
    resolve: bool,
) -> dict:
    """Construct an AlertManager-compatible alert payload."""
    now = _iso8601_now()

    alert: dict = {
        "labels": {
            "alertname": alert_name,
            "severity": severity,
            "instance": instance,
            "category": "test",
            "job": "infrawatch-test",
            "monitor": "infrawatch",
            "environment": "production",
        },
        "annotations": {
            "summary": f"[TEST] {alert_name} — InfraWatch pipeline verification",
            "description": (
                f"This is a test alert fired by scripts/alert_test.py at {now}. "
                "It verifies that the alert pipeline from AlertManager to your "
                "notification channel (email/Slack) is working correctly. "
                "You may safely ignore this alert."
            ),
        },
        "startsAt": now,
        "generatorURL": "http://localhost:9090/graph",
    }

    if resolve:
        # Setting endsAt in the past tells AlertManager the alert has resolved
        alert["endsAt"] = _iso8601_now(offset_seconds=-60)

    return alert


def build_watchdog_alert() -> dict:
    """Build a watchdog alert identical to the always-firing rule."""
    now = _iso8601_now()
    return {
        "labels": {
            "alertname": "WatchdogAlwaysFiring",
            "severity": "none",
            "category": "watchdog",
            "monitor": "infrawatch",
        },
        "annotations": {
            "summary": "InfraWatch watchdog — manual test",
            "description": "Manual watchdog test fired by alert_test.py.",
        },
        "startsAt": now,
        "generatorURL": "http://localhost:9090/graph",
    }


# ── Main ─────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        description="InfraWatch alert pipeline tester",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python scripts/alert_test.py\n"
            "  python scripts/alert_test.py --severity critical\n"
            "  python scripts/alert_test.py --resolve\n"
            "  python scripts/alert_test.py --watchdog\n"
        ),
    )
    parser.add_argument(
        "--alertmanager",
        default="http://localhost:9093",
        metavar="URL",
        help="AlertManager base URL (default: http://localhost:9093)",
    )
    parser.add_argument(
        "--name",
        default="InfraWatchTestAlert",
        metavar="NAME",
        help="Alert name to use (default: InfraWatchTestAlert)",
    )
    parser.add_argument(
        "--severity",
        choices=["critical", "warning", "info"],
        default="warning",
        help="Alert severity to fire (default: warning)",
    )
    parser.add_argument(
        "--instance",
        default="test-host:0",
        metavar="INSTANCE",
        help="Instance label value (default: test-host:0)",
    )
    parser.add_argument(
        "--resolve",
        action="store_true",
        help="Send a resolved (ended) alert instead of a firing one",
    )
    parser.add_argument(
        "--watchdog",
        action="store_true",
        help="Fire a watchdog test alert instead of a regular test alert",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        dest="list_alerts",
        help="List currently active alerts in AlertManager and exit",
    )

    args = parser.parse_args()
    client = AlertManagerClient(args.alertmanager)

    log.info("")
    log.info("InfraWatch Alert Pipeline Tester")
    log.info("=" * 50)
    log.info(f"AlertManager: {args.alertmanager}")
    log.info("")

    # ── Health check ────────────────────────────────────────
    log.info("Checking AlertManager health …")
    if not client.health():
        log.error(
            f"AlertManager at {args.alertmanager} is not reachable. "
            "Ensure the InfraWatch stack is running: docker compose up -d"
        )
        return 1
    log.info("AlertManager is healthy.\n")

    # ── List mode ────────────────────────────────────────────
    if args.list_alerts:
        try:
            alerts = client.get_alerts()
        except RuntimeError as exc:
            log.error(f"Failed to retrieve alerts: {exc}")
            return 1

        if not alerts:
            log.info("No active alerts in AlertManager.")
        else:
            log.info(f"Active alerts ({len(alerts)}):")
            for alert in alerts:
                labels = alert.get("labels", {})
                annotations = alert.get("annotations", {})
                state = alert.get("status", {}).get("state", "unknown")
                log.info(
                    f"  [{state.upper()}] {labels.get('alertname')} "
                    f"severity={labels.get('severity')} "
                    f"instance={labels.get('instance')}"
                )
                if annotations.get("summary"):
                    log.info(f"           {annotations['summary']}")
        return 0

    # ── Build alert payload ──────────────────────────────────
    if args.watchdog:
        alerts = [build_watchdog_alert()]
        label = "Watchdog test"
    else:
        alerts = [
            build_test_alert(
                alert_name=args.name,
                severity=args.severity,
                instance=args.instance,
                resolve=args.resolve,
            )
        ]
        label = f"{'RESOLVE' if args.resolve else 'FIRE'}: {args.name} [{args.severity}]"

    # ── Send alert ───────────────────────────────────────────
    log.info(f"Sending alert: {label}")
    try:
        status, body = client.post_alerts(alerts)
    except ConnectionError as exc:
        log.error(str(exc))
        return 1

    if status in (200, 201):
        log.info(f"AlertManager accepted the alert (HTTP {status}).")
    else:
        log.error(f"AlertManager rejected the alert (HTTP {status}): {body}")
        return 1

    # ── Verify alert appeared ────────────────────────────────
    if not args.resolve:
        log.info("Waiting 3 seconds then verifying alert appears in active list …")
        time.sleep(3)
        try:
            active = client.get_alerts()
        except RuntimeError as exc:
            log.warning(f"Could not verify: {exc}")
            active = []

        found = any(
            a.get("labels", {}).get("alertname") == (args.name if not args.watchdog else "WatchdogAlwaysFiring")
            for a in active
        )
        if found:
            log.info("✓ Alert confirmed active in AlertManager.")
        else:
            log.warning(
                "Alert not yet visible in the active list. "
                "AlertManager may be grouping or waiting on group_wait. "
                "Check the AlertManager UI at http://localhost:9093."
            )

    log.info("")
    log.info("Test complete.")
    log.info(f"  → AlertManager UI : {args.alertmanager}")
    log.info(f"  → Grafana         : http://localhost:3000")
    log.info("")
    log.info(
        "If email/Slack notifications are configured, "
        "you should receive a notification within the group_wait period (default: 30s)."
    )
    log.info("")
    return 0


if __name__ == "__main__":
    sys.exit(main())
