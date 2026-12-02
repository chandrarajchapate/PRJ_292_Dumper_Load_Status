"""
PRJ_292 — Real-Time Dumper Load Status Visibility
Flask backend: role-based JWT auth, real-time push via Server-Sent Events,
alert acknowledgement workflow, dispatch recommendations, PDF shift
reports, audit logging, and login rate limiting — all over a real SQLite
store fed by a background sensor simulator and a trained AI classifier.

Run:  python3 app.py
Then open http://localhost:5000 in a browser.

Demo logins:
  operator   / operator123    (role: shovel_operator)
  supervisor / supervisor123  (role: supervisor)
  admin      / admin123       (role: admin)
"""

import csv
import datetime
import functools
import io
import json
import logging
import os
import time

import jwt
from flask import Flask, Response, jsonify, request, send_file, send_from_directory
from werkzeug.security import check_password_hash, generate_password_hash
from dotenv import load_dotenv

import analytics
import database
import dispatch
import maintenance
import notifications
import reports
import simulator

load_dotenv()

SECRET_KEY = os.environ.get("PRJ292_SECRET", "dev-secret-change-in-production")
PORT = int(os.environ.get("PRJ292_PORT", "5000"))

ROLE_RANK = {"shovel_operator": 1, "supervisor": 2, "admin": 3}
DEMO_USERS = [
    ("operator", "operator123", "shovel_operator"),
    ("supervisor", "supervisor123", "supervisor"),
    ("admin", "admin123", "admin"),
]

app = Flask(__name__, static_folder="static", static_url_path="")

# ---------------------------------------------------------------------------
# Audit logging
# ---------------------------------------------------------------------------
LOG_PATH = os.path.join(os.path.dirname(__file__), "audit.log")
logger = logging.getLogger("prj292.audit")
logger.setLevel(logging.INFO)
_handler = logging.FileHandler(LOG_PATH)
_handler.setFormatter(logging.Formatter("%(asctime)s | %(message)s"))
if not logger.handlers:
    logger.addHandler(_handler)


def audit(event, **fields):
    detail = " ".join(f"{k}={v}" for k, v in fields.items())
    logger.info(f"{event} | {detail}")


# ---------------------------------------------------------------------------
# Simple in-memory login rate limiting (per source IP)
# ---------------------------------------------------------------------------
_failed_logins = {}  # ip -> list[timestamps]
RATE_LIMIT_WINDOW = 60
RATE_LIMIT_MAX_ATTEMPTS = 5


def _rate_limited(ip):
    now = time.time()
    attempts = [t for t in _failed_logins.get(ip, []) if now - t < RATE_LIMIT_WINDOW]
    _failed_logins[ip] = attempts
    return len(attempts) >= RATE_LIMIT_MAX_ATTEMPTS


def _record_failed_login(ip):
    _failed_logins.setdefault(ip, []).append(time.time())


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------

def _decode_token(token):
    return jwt.decode(token, SECRET_KEY, algorithms=["HS256"])


def _token_from_request():
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header.split(" ", 1)[1]
    # EventSource (SSE) can't set custom headers, so also accept ?token=
    return request.args.get("token")


def require_auth(min_role=None):
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            token = _token_from_request()
            if not token:
                return jsonify({"error": "Missing or malformed Authorization header"}), 401
            try:
                payload = _decode_token(token)
            except jwt.ExpiredSignatureError:
                return jsonify({"error": "Token expired, please log in again"}), 401
            except jwt.InvalidTokenError:
                return jsonify({"error": "Invalid token"}), 401

            if min_role and ROLE_RANK.get(payload.get("role"), 0) < ROLE_RANK[min_role]:
                audit("ACCESS_DENIED", user=payload.get("sub"), role=payload.get("role"), endpoint=request.path)
                return jsonify({"error": f"Requires role '{min_role}' or higher"}), 403

            request.user = payload
            return fn(*args, **kwargs)

        return wrapper

    return decorator


@app.post("/api/login")
def login():
    ip = request.remote_addr or "unknown"
    if _rate_limited(ip):
        audit("LOGIN_RATE_LIMITED", ip=ip)
        return jsonify({"error": "Too many failed attempts. Try again in a minute."}), 429

    data = request.get_json(silent=True) or {}
    username = data.get("username", "")
    password = data.get("password", "")

    user = database.get_user(username)
    if not user or not check_password_hash(user["password_hash"], password):
        _record_failed_login(ip)
        audit("LOGIN_FAILED", username=username, ip=ip)
        return jsonify({"error": "Invalid username or password"}), 401

    payload = {
        "sub": username,
        "role": user["role"],
        "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=8),
        "iat": datetime.datetime.now(datetime.timezone.utc),
    }
    token = jwt.encode(payload, SECRET_KEY, algorithm="HS256")
    audit("LOGIN_SUCCESS", username=username, role=user["role"], ip=ip)
    return jsonify({"token": token, "role": user["role"], "username": username})


# ---------------------------------------------------------------------------
# Core API
# ---------------------------------------------------------------------------

@app.get("/api/dumpers")
@require_auth()
def get_dumpers():
    return jsonify(database.latest_readings())


@app.get("/api/dumpers/<dumper_id>/history")
@require_auth()
def get_history(dumper_id):
    return jsonify(database.history_for(dumper_id))


@app.get("/api/alerts")
@require_auth()
def get_alerts():
    return jsonify(database.recent_alerts())


@app.patch("/api/alerts/<int:alert_id>/ack")
@require_auth(min_role="supervisor")
def ack_alert(alert_id):
    updated = database.acknowledge_alert(alert_id, request.user["sub"])
    if not updated:
        return jsonify({"error": "Alert not found"}), 404
    audit("ALERT_ACKNOWLEDGED", alert_id=alert_id, by=request.user["sub"])
    return jsonify(updated)


@app.get("/api/dispatch/recommend")
@require_auth()
def dispatch_recommend():
    return jsonify(dispatch.build_recommendation(database.latest_readings()))


@app.get("/api/reports/shift.pdf")
@require_auth(min_role="supervisor")
def shift_report():
    hours = request.args.get("hours", default=8, type=int)
    buffer = reports.generate_shift_report_pdf(window_hours=hours, generated_by=request.user["sub"])
    audit("SHIFT_REPORT_DOWNLOADED", by=request.user["sub"], window_hours=hours)
    return send_file(
        buffer,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"prj292_shift_report_{datetime.date.today()}.pdf",
    )


@app.get("/api/health")
def health():
    return jsonify({"status": "ok", "service": "PRJ_292 dumper load API"})


# ---------------------------------------------------------------------------
# Predictive maintenance
# ---------------------------------------------------------------------------

@app.get("/api/maintenance")
@require_auth()
def get_maintenance():
    fleet = database.latest_machine_health()
    for row in fleet:
        row["recommended_action"] = maintenance.recommended_action(row["risk_level"])
    return jsonify(fleet)


@app.get("/api/maintenance/<dumper_id>/history")
@require_auth()
def get_maintenance_history(dumper_id):
    return jsonify(database.machine_health_history(dumper_id))


# ---------------------------------------------------------------------------
# Fleet analytics
# ---------------------------------------------------------------------------

@app.get("/api/analytics/fleet")
@require_auth()
def get_fleet_analytics():
    hours = request.args.get("hours", default=8, type=int)
    return jsonify(analytics.fleet_summary(window_hours=hours))


# ---------------------------------------------------------------------------
# GPS positions
# ---------------------------------------------------------------------------

@app.get("/api/positions")
@require_auth()
def get_positions():
    return jsonify(
        {
            "site_bounds": {
                "lat_min": simulator.SITE_LAT_MIN,
                "lat_max": simulator.SITE_LAT_MAX,
                "lon_min": simulator.SITE_LON_MIN,
                "lon_max": simulator.SITE_LON_MAX,
            },
            "positions": database.all_positions(),
        }
    )


# ---------------------------------------------------------------------------
# Notifications (simulated multi-channel dispatch log)
# ---------------------------------------------------------------------------

@app.get("/api/notifications")
@require_auth(min_role="supervisor")
def get_notifications():
    return jsonify(database.recent_notifications())


# ---------------------------------------------------------------------------
# CSV shift export (a lighter alternative to the PDF report)
# ---------------------------------------------------------------------------

@app.get("/api/reports/shift.csv")
@require_auth(min_role="supervisor")
def shift_report_csv():
    hours = request.args.get("hours", default=8, type=int)
    summary = analytics.fleet_summary(window_hours=hours)

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["dumper_id", "cycles", "utilization_percent", "avg_fill_percent",
         "overload_rate_percent", "efficiency_score", "readings"]
    )
    for row in summary["dumpers"]:
        writer.writerow(
            [row["dumper_id"], row["cycles"], row["utilization_percent"],
             row["avg_fill_percent"], row["overload_rate_percent"],
             row["efficiency_score"], row["readings"]]
        )

    audit("SHIFT_REPORT_CSV_DOWNLOADED", by=request.user["sub"], window_hours=hours)
    mem = io.BytesIO(buffer.getvalue().encode("utf-8"))
    return send_file(
        mem,
        mimetype="text/csv",
        as_attachment=True,
        download_name=f"prj292_shift_report_{datetime.date.today()}.csv",
    )


# ---------------------------------------------------------------------------
# Shift assignments
# ---------------------------------------------------------------------------

@app.get("/api/assignments")
@require_auth()
def get_assignments():
    return jsonify(database.list_assignments())


@app.post("/api/assignments")
@require_auth(min_role="supervisor")
def create_assignment():
    data = request.get_json(silent=True) or {}
    dumper_id = data.get("dumper_id")
    operator_username = data.get("operator_username")
    shift_label = data.get("shift_label", "Day Shift")

    if not dumper_id or not operator_username:
        return jsonify({"error": "dumper_id and operator_username are required"}), 400
    if not database.get_user(operator_username):
        return jsonify({"error": f"No such user '{operator_username}'"}), 404

    record = database.create_assignment(dumper_id, operator_username, shift_label, request.user["sub"])
    audit("ASSIGNMENT_CREATED", dumper_id=dumper_id, operator=operator_username, by=request.user["sub"])
    return jsonify(record), 201


# ---------------------------------------------------------------------------
# Admin — user management
# ---------------------------------------------------------------------------

@app.get("/api/users")
@require_auth(min_role="admin")
def list_users():
    return jsonify(database.list_users())


@app.post("/api/users")
@require_auth(min_role="admin")
def create_user():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    role = data.get("role", "shovel_operator")

    if not username or not password:
        return jsonify({"error": "username and password are required"}), 400
    if role not in ROLE_RANK:
        return jsonify({"error": f"role must be one of {list(ROLE_RANK)}"}), 400
    if len(password) < 6:
        return jsonify({"error": "password must be at least 6 characters"}), 400

    created = database.create_user(username, generate_password_hash(password), role)
    if not created:
        return jsonify({"error": f"User '{username}' already exists"}), 409

    audit("USER_CREATED", username=username, role=role, by=request.user["sub"])
    return jsonify({"username": username, "role": role}), 201


@app.patch("/api/users/<username>/role")
@require_auth(min_role="admin")
def change_user_role(username):
    data = request.get_json(silent=True) or {}
    role = data.get("role")
    if role not in ROLE_RANK:
        return jsonify({"error": f"role must be one of {list(ROLE_RANK)}"}), 400

    updated = database.update_user_role(username, role)
    if not updated:
        return jsonify({"error": "User not found"}), 404

    audit("USER_ROLE_CHANGED", username=username, role=role, by=request.user["sub"])
    return jsonify({"username": username, "role": role})


@app.delete("/api/users/<username>")
@require_auth(min_role="admin")
def remove_user(username):
    if username == request.user["sub"]:
        return jsonify({"error": "You cannot delete your own account"}), 400

    deleted = database.delete_user(username)
    if not deleted:
        return jsonify({"error": "User not found"}), 404

    audit("USER_DELETED", username=username, by=request.user["sub"])
    return jsonify({"deleted": username})


# ---------------------------------------------------------------------------
# Real-time push — Server-Sent Events
# ---------------------------------------------------------------------------

@app.get("/api/stream")
@require_auth()
def stream():
    def event_stream():
        last_alert_id = None
        while True:
            dumpers = database.latest_readings()
            alerts = database.recent_alerts(limit=10)
            payload = {"dumpers": dumpers, "alerts": alerts, "ts": time.time()}
            yield f"data: {json.dumps(payload)}\n\n"
            time.sleep(1.5)

    return Response(event_stream(), mimetype="text/event-stream")


# ---------------------------------------------------------------------------
# Frontend
# ---------------------------------------------------------------------------

@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


# ---------------------------------------------------------------------------

def _seed_demo_users():
    for username, password, role in DEMO_USERS:
        database.create_user_if_missing(username, generate_password_hash(password), role)


if __name__ == "__main__":
    database.init_db()
    _seed_demo_users()
    simulator.start_background_simulator()
    print(f"PRJ_292 backend running at http://localhost:{PORT}")
    print("Demo logins -> operator/operator123, supervisor/supervisor123, admin/admin123")
    app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False)
