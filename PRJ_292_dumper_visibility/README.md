# PRJ_292 — Real-Time Dumper Load Status Visibility

A complete, runnable, full-stack industry-style prototype for: *"Design
and develop a solution for real-time visibility of dumper load status to
shovel operator using modern technologies to improve performance,
automation, security, scalability, and real-world usability."*

Real backend, real database, **two independently trained AI/ML models**,
real authentication, real-time push, role-based access control, GPS fleet
mapping, predictive maintenance, fleet analytics, multi-channel
notification dispatch, PDF/CSV reporting, audit logging, rate limiting,
and 36 automated tests — all runnable on your own machine.

## Architecture

```
 Dumper sensors                    Cloud / backend layer (this project)                        Shovel operator /
┌──────────────┐   ┌────────────────────────────────────────────────────┐   ┌─────────────────────────────────────┐
│ simulator.py  │──>│ ai_model.py       Load classifier (RandomForest)   │   │ static/index.html + dashboard.js      │
│ (stand-in for │   │ maintenance.py    Predictive maintenance model     │──>│  · Live Ops   (fleet + alerts + SSE)  │
│  IoT load-cell│   │ analytics.py      Fleet KPI / efficiency engine    │   │  · Maintenance (risk cards)           │
│  + fill sensor│   │ dispatch.py       Dispatch recommendation engine   │<->│  · Analytics  (charts + table)        │
│  + GPS + engine│  │ notifications.py Simulated webhook/email dispatch │   │  · Fleet Map  (live GPS SVG)           │
│  telemetry)   │   │ database.py       SQLite: dumpers/readings/alerts/ │   │  · Notifications (dispatch log)       │
│              │   │                   machine_health/notifications/    │   │  · Admin (users + shift assignments)  │
│              │   │                   positions/assignments/users      │   │                                       │
│              │   │ reports.py        PDF + CSV shift report generator │   │                                       │
│              │   │ app.py            Flask API, JWT auth + RBAC,      │   │                                       │
│              │   │                   rate limiting, audit logging,    │   │                                       │
│              │   │                   Server-Sent Events stream        │   │                                       │
└──────────────┘   └────────────────────────────────────────────────────┘   └─────────────────────────────────────┘
```

## Features

### Core visibility (original scope)
- **Real-time push, not polling** — `/api/stream` (Server-Sent Events) pushes live dumper state and alerts to the dashboard every 1.5s.
- **AI load classification** — a `RandomForestClassifier` (scikit-learn) trained at startup, classifying every reading as `EMPTY / UNDER_LOADED / OPTIMAL / OVERLOADED` with a confidence score.
- **Dispatch recommendation engine** (`dispatch.py`) — turns raw status into an actionable suggestion: which dumper to send next, which are approaching optimal, which need to be held for correction.

### Predictive maintenance & analytics (new)
- **Predictive maintenance model** (`maintenance.py`) — a second, independently trained `RandomForestRegressor` estimates a `0–100%` failure-risk score per dumper from simulated engine hours, vibration, oil temperature, brake wear, and load stress, and classifies it `LOW / MEDIUM / HIGH / CRITICAL` with a recommended action. Risk escalations automatically raise alerts and fire notifications.
- **Fleet analytics engine** (`analytics.py`) — computes per-dumper utilization %, completed haul-cycle counts, overload rate, and a blended efficiency score over a selectable shift window (1h/4h/8h/24h), plus fleet-wide totals. Rendered as a bar chart + sortable table.
- **Live GPS fleet map** — each dumper is simulated moving between a loading zone and a dump zone along a haul road; positions are persisted and rendered as an animated SVG minimap with live status coloring.
- **Simulated multi-channel notifications** (`notifications.py`) — critical events (overloads, high/critical maintenance risk, connectivity loss) dispatch simulated webhook/email notifications, logged to a queryable `/api/notifications` feed — the integration point a real deployment would wire to Slack/SMTP/SNS.
- **Shift assignments** — supervisors/admins can assign an operator to a dumper for a named shift; assignments are tracked in the database and listed for the whole team.
- **Admin user management** — admins can create accounts, change roles, and delete users entirely from the UI, backed by real API endpoints (no more hardcoded-only accounts).
- **CSV shift export** — a lighter, spreadsheet-friendly alternative to the PDF shift report, generated from the same analytics engine.

### Platform / security (original scope, still present)
- **Role-based access control (RBAC)** — three account tiers:
  | Role | Username | Password | Can do |
  |---|---|---|---|
  | Shovel Operator | `operator` | `operator123` | View dumpers, alerts, dispatch, maintenance, analytics, map |
  | Supervisor | `supervisor` | `supervisor123` | Everything above + acknowledge alerts + reports + notifications + shift assignments |
  | Admin | `admin` | `admin123` | Full access, including user management |
- **Password security** — passwords are hashed with `werkzeug.security` (PBKDF2), never stored in plaintext.
- **Login rate limiting** — 5 failed attempts from an IP within 60s blocks further attempts (brute-force protection).
- **Audit logging** — every login, access-denied event, alert acknowledgement, report/export download, user/role/assignment change is written to `audit.log` with timestamp and actor.
- **Alert acknowledgement workflow** — supervisors/admins can acknowledge alerts; acknowledgement (who, when) is persisted and shown in the UI.
- **PDF shift reports** (`reports.py`, via `reportlab`) — downloadable, real PDF summarizing alert counts and per-dumper performance over a shift window.
- **Automated tests** — 36 unit/integration tests (`tests/`) covering both AI/ML models, the dispatch engine, the analytics engine, and the full API surface (auth, RBAC, alerts, maintenance, analytics, positions, notifications, assignments, admin user management) via Flask's test client.
- **Config via environment** — secret key and port are environment-driven (`.env`), not hardcoded, via `python-dotenv`.
- **Docker-ready** — `Dockerfile` + `docker-compose.yml` included for containerized deployment.

## Run it

```bash
cd PRJ_292_dumper_visibility
pip install -r requirements.txt
python3 app.py
```

Open **http://localhost:5000**. Try all three demo logins to see how the UI changes with role — the tab bar itself changes (Admin tab only appears for `admin`), and buttons like report/CSV export and alert acknowledgement only appear for `supervisor`/`admin`.

### Run with Docker instead

```bash
docker compose up --build
```

### Run the test suite

```bash
python3 -m unittest discover -s tests -v
```

All 36 tests should pass.

## Tour of the dashboard tabs

- **Live Ops** — the original real-time fleet grid, dispatch recommendation, live alert feed, and fleet-fill trend chart, all pushed over SSE.
- **Maintenance** — per-dumper predictive-maintenance risk cards (risk score, engine hours, vibration, oil temp, brake wear, recommended action).
- **Analytics** — fleet KPIs (utilization, cycles, efficiency) as a bar chart and table, filterable by shift window.
- **Fleet Map** — an animated SVG map showing each dumper's live GPS position moving between the loading zone and the dump zone.
- **Notifications** — the simulated outbound notification log (supervisor+).
- **Admin** — create/delete users, change roles, and assign operators to dumpers for a shift (admin only).

## Verifying it's real, end to end

```bash
# 1. No token -> rejected
curl http://localhost:5000/api/dumpers                      # 401

# 2. Real JWT login
curl -X POST http://localhost:5000/api/login \
  -H "Content-Type: application/json" \
  -d '{"username":"operator","password":"operator123"}'

# 3. Operator cannot acknowledge alerts (RBAC enforced)
curl -X PATCH http://localhost:5000/api/alerts/1/ack \
  -H "Authorization: Bearer <operator_token>"             # 403

# 4. Supervisor can
curl -X PATCH http://localhost:5000/api/alerts/1/ack \
  -H "Authorization: Bearer <supervisor_token>"            # 200

# 5. Predictive maintenance risk per dumper
curl http://localhost:5000/api/maintenance \
  -H "Authorization: Bearer <token>"

# 6. Fleet efficiency analytics over the last 8 hours
curl "http://localhost:5000/api/analytics/fleet?hours=8" \
  -H "Authorization: Bearer <token>"

# 7. Only admins can manage users
curl -X POST http://localhost:5000/api/users \
  -H "Authorization: Bearer <supervisor_token>" \
  -H "Content-Type: application/json" \
  -d '{"username":"newop","password":"secret123"}'          # 403
curl -X POST http://localhost:5000/api/users \
  -H "Authorization: Bearer <admin_token>" \
  -H "Content-Type: application/json" \
  -d '{"username":"newop","password":"secret123"}'          # 201

# 8. Real PDF / CSV, not stubs
curl http://localhost:5000/api/reports/shift.pdf \
  -H "Authorization: Bearer <supervisor_token>" -o report.pdf
curl http://localhost:5000/api/reports/shift.csv \
  -H "Authorization: Bearer <supervisor_token>" -o report.csv
file report.pdf                                              # "PDF document"

# 9. Live push — watch events stream in real time
curl -N "http://localhost:5000/api/stream?token=<token>"
```

## What is and isn't "real" here

**Real:** both AI/ML models (load classifier + predictive maintenance),
JWT auth, RBAC, rate limiting, audit logging, database, SSE push, dispatch
engine, fleet analytics engine, notification dispatch log, PDF/CSV
generation, admin user management, shift assignments, dashboard — all
genuinely functioning, tested code.

**Simulated by necessity** (no physical hardware, GPS units, or cloud
account exists in this environment): dumper sensor readings, engine
telemetry, and GPS position (`simulator.py` generates all synthetic
telemetry); outbound notifications (`notifications.py` logs to the
database instead of calling a real Slack/SMTP/SNS endpoint); the data
store is SQLite on your machine rather than a managed cloud database.
`simulator.py` is the one piece you'd swap for a real MQTT/AWS IoT Core +
GPS subscriber in an actual field deployment — everything downstream
would not need to change.

## Path to a real field deployment

1. Replace `simulator.py` with an AWS IoT Core (or MQTT) subscriber receiving readings from real load cells, GPS units, and engine-health sensors (CAN bus / telematics).
2. Swap SQLite for DynamoDB or RDS for multi-node scalability.
3. Point `notifications.py`'s `_send` function at a real Slack incoming webhook, SMTP relay, or SNS topic — every caller already goes through that one function.
4. Retrain `maintenance.py` against real work-order / failure-ticket history instead of the synthetic formula-based labels used here.
5. Move the JWT secret to a real secrets manager (AWS Secrets Manager / Vault), not `.env`.
6. Replace the three demo accounts with real per-operator accounts and SSO/IAM integration (the admin user-management API is already in place to build on).
7. Put the app behind a production WSGI server (gunicorn) + HTTPS + a reverse proxy (nginx), not Flask's dev server — the Dockerfile is a starting point for this.
8. Add CI running the existing 36-test suite on every commit.
9. Extend audit logging to a centralized log store (e.g. CloudWatch) for compliance, aligned with the NIST AI RMF reference in your deck.
10. Swap the fleet map's synthetic lat/lon bounding box for real site survey coordinates and a proper basemap/tile layer.

## Also included

`ai_load_classifier.py` — the same load-classification model as a
standalone, independently runnable, annotated script, if you want to demo
just the training/evaluation process separate from the full web app.
