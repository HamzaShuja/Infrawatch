# InfraWatch

![Prometheus](https://img.shields.io/badge/Prometheus-v2.51.2-E6522C?logo=prometheus&logoColor=white)
![Grafana](https://img.shields.io/badge/Grafana-v10.4.2-F46800?logo=grafana&logoColor=white)
![AlertManager](https://img.shields.io/badge/AlertManager-v0.27.0-E6522C?logo=prometheus&logoColor=white)
![Docker](https://img.shields.io/badge/Docker%20Compose-v2-2496ED?logo=docker&logoColor=white)
![Ansible](https://img.shields.io/badge/Ansible-IaC-EE0000?logo=ansible&logoColor=white)
![Alert rules](https://img.shields.io/badge/Alert%20rules-48-blue)
![License](https://img.shields.io/badge/License-MIT-green)

**A production-grade, self-hosted infrastructure monitoring and alerting platform** built on Prometheus, Grafana, AlertManager, Node Exporter, cAdvisor, and Blackbox Exporter — deployed as a single Docker Compose stack and provisioned end-to-end with Ansible.

One `docker compose up -d` gives you host metrics, container metrics, external endpoint probing, 48 alert rules, severity-based routing with storm suppression, and three auto-provisioned dashboards — no cloud dependency and no per-host licensing.

---

## What It Does

- **Host metrics** — CPU, memory, disk, network, and system-level events via Node Exporter
- **Container metrics** — per-container CPU, memory, network, and I/O via cAdvisor
- **Endpoint probing** — HTTP availability, response time, SSL certificate expiry, TCP and ICMP via Blackbox Exporter (9 probe modules)
- **Smart alerting** — 48 alert rules across 4 files, severity-based routing, 6 inhibition chains, and HTML + plain-text email templates
- **Auto-provisioned dashboards** — three Grafana dashboards (39 panels) loaded automatically on first run
- **Infrastructure as Code** — a single Ansible playbook hardens the OS, installs Docker, deploys the stack, and registers a systemd service

---

## Architecture

![Architecture and data flow](diagrams/architecture.png)

Prometheus scrapes the three exporters and AlertManager on a 15-second pull cycle, evaluates 48 rules, and pushes firing alerts to AlertManager, which routes them by severity to email or Slack. Grafana queries Prometheus over PromQL on demand. Everything runs on a dedicated Docker bridge network using container DNS, so no IP addresses are hardcoded.

See also: [alert routing & inhibition](diagrams/alert_routing.png) · [Ansible deployment pipeline](diagrams/deployment.png).

---

## Quick Start

### Prerequisites

| Requirement | Minimum version |
|---|---|
| Docker Engine | 20.10+ |
| Docker Compose v2 | 2.20+ |
| Python | 3.10+ (for scripts) |
| Available RAM | 2 GB |
| Available disk | 5 GB |

### 1. Clone and configure

```bash
git clone https://github.com/your-username/infrawatch.git
cd infrawatch
cp .env.example .env          # set Grafana password and SMTP settings
```

### 2. Validate before you start

```bash
pip install -r requirements.txt
python scripts/preflight.py        # checks Docker, ports, disk, and config
python scripts/validate_config.py  # checks all 48 rules and configs (no Docker needed)
```

### 3. Start the stack

```bash
docker compose up -d
```

### 4. Access the interfaces

| Interface | URL | Default credentials |
|---|---|---|
| Grafana | http://localhost:3000 | admin / (your `.env` password) |
| Prometheus | http://localhost:9090 | — |
| AlertManager | http://localhost:9093 | — |
| Node Exporter | http://localhost:9100/metrics | — |
| cAdvisor | http://localhost:8080 | — |
| Blackbox Exporter | http://localhost:9115 | — |

> Set `GRAFANA_ADMIN_PASSWORD` in `.env` before exposing Grafana anywhere beyond localhost.

---

## Dashboards

Three dashboards are provisioned automatically on first run — no manual import.

| Dashboard | Panels | Contents |
|---|---|---|
| **Infrastructure Health** | 15 | CPU / memory / disk / load gauges, I/O and network throughput, filesystem table |
| **Container Monitoring** | 12 | Per-container CPU, throttling, memory working set, network I/O (cAdvisor) |
| **Network Connectivity** | 12 | Endpoint UP/DOWN, probe latency, HTTP codes, SSL days-to-expiry, ICMP & TCP |

Dashboard captures will be added to `docs/screenshots/`.

---

## Alert Rules

48 rules across four files, validated for completeness by `scripts/validate_config.py`.

| File | Rules | Severity mix | Covers |
|---|---|---|---|
| `host_alerts.yml` | 19 | warning + critical + info | CPU, memory, swap, OOM, disk, predictive fill, disk I/O, NIC errors/down, systemd, clock skew, ECC |
| `container_alerts.yml` | 10 | warning + critical | killed, absent, restart loops, CPU, throttling, memory, volume I/O, network |
| `network_alerts.yml` | 9 | warning + critical | probe failed/slow, HTTP failure, SSL expiring/critical/expired, ICMP, TCP |
| `service_alerts.yml` | 10 | mixed | Prometheus / AlertManager / Grafana self-health, service down, watchdog |
| **Total** | **48** | 18 critical · 28 warning · 1 info · 1 watchdog | — |

### Routing

```
critical → immediate email   (group_wait 10s, repeat 1h)
warning  → batched email      (group_wait 30s, repeat 4h)
info     → daily email        (group_wait 5m,  repeat 24h)
watchdog → blackhole          (dead-man's switch — never delivered)
```

Six inhibition rules prevent alert storms: if a host goes unreachable (`PrometheusTargetMissing`), all its warning/info alerts are suppressed; critical CPU/memory/disk alerts suppress their warning counterparts; and the SSL chain keeps only the most severe certificate alert. See [`diagrams/alert_routing.png`](diagrams/alert_routing.png).

---

## Ansible Deployment

Deploy the whole platform to a remote Linux host in one run:

```bash
pip install ansible
vim ansible/inventory.ini        # set your server IP
cd ansible
ansible-playbook site.yml                 # full deployment
ansible-playbook site.yml --tags docker   # Docker only
ansible-playbook site.yml --tags infrawatch
ansible-playbook site.yml --check         # dry-run
```

The playbook runs three roles in order — `common` (UFW, fail2ban, unattended-upgrades, sysctl), `docker` (Engine + Compose plugin), and `infrawatch` (configs, `.env` from Jinja2, compose up, systemd unit) — and finishes only after a health gate confirms Prometheus and Grafana both return HTTP 200. See [`diagrams/deployment.png`](diagrams/deployment.png).

---

## Validation & Evidence

InfraWatch ships its own validators so anyone can verify the repository without deploying it:

```bash
$ python scripts/validate_config.py
  RESULT: 48 rules | 8 scrape jobs | 6 inhibitions | 9 probe modules | 39 panels
  Field completeness: PASS  |  YAML/JSON parse: PASS
```

Captured runs of both validators are in [`docs/evidence/`](docs/evidence/).

---

## Testing the Alert Pipeline

```bash
python scripts/alert_test.py --severity warning   # fire a test alert
python scripts/alert_test.py --severity critical
python scripts/alert_test.py --watchdog           # test the dead-man's switch
python scripts/alert_test.py --list               # list active alerts
python scripts/alert_test.py --resolve            # resolve the test alert
```

---

## Project Structure

```
infrawatch/
├── docker-compose.yml          Six-service stack, pinned versions
├── .env.example                Environment template
├── requirements.txt
├── prometheus/
│   ├── prometheus.yml          8 scrape jobs + AlertManager target
│   └── rules/                  48 alert rules (host/container/network/service)
├── alertmanager/
│   ├── config.yml              Routing tree, 6 inhibitions, 3 receivers
│   └── templates/email.tmpl    HTML + plain-text email
├── grafana/
│   ├── provisioning/           Datasource + dashboard loader
│   └── dashboards/             3 dashboards, 39 panels
├── blackbox/config.yml         9 probe modules
├── ansible/                    site.yml + common/docker/infrawatch roles
├── scripts/
│   ├── preflight.py            Host environment validation
│   ├── alert_test.py           Alert pipeline tester
│   └── validate_config.py      Static config validator (CI-friendly)
├── diagrams/                   architecture / routing / deployment (SVG + PNG)
└── docs/
    ├── evidence/               Captured validation output
    └── screenshots/            Dashboard & AlertManager captures
```

---

## Useful Commands

```bash
docker compose ps                              # running containers
docker compose logs -f prometheus              # follow logs
curl -X POST http://localhost:9090/-/reload    # reload Prometheus config
curl -X POST http://localhost:9093/-/reload    # reload AlertManager config
docker compose down                            # stop
docker compose down -v                         # stop and wipe metric history
```

---

## Troubleshooting

**Grafana shows "No data"** — wait ~60s after startup for the first scrape cycle.
**Ports already in use** — run `python scripts/preflight.py` to find the conflict, then edit `.env`.
**AlertManager not sending email** — run `python scripts/alert_test.py`, check `docker compose logs alertmanager`, verify SMTP in `.env`.
**Permission errors on Linux** — Node Exporter and cAdvisor need host access; run as a user in the `docker` group.

---

## Author

Designed, built, and documented by **Hamza Shuja**.

## License

MIT License — see [LICENSE](LICENSE). Copyright © 2026 Hamza Shuja.
