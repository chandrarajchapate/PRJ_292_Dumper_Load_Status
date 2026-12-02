"""SQLite persistence layer — stands in for the cloud data store
(e.g. DynamoDB / RDS) described in the project's architecture."""

import sqlite3
import time
import os

DB_PATH = os.environ.get(
    "PRJ292_DB_PATH", os.path.join(os.path.dirname(__file__), "dumper_data.db")
)


def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS dumpers (
            id TEXT PRIMARY KEY,
            rated_capacity_kg REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dumper_id TEXT NOT NULL,
            ts REAL NOT NULL,
            weight_kg REAL NOT NULL,
            fill_percent REAL NOT NULL,
            status TEXT NOT NULL,
            confidence REAL NOT NULL,
            connected INTEGER NOT NULL DEFAULT 1
        );

        CREATE INDEX IF NOT EXISTS idx_readings_dumper_ts
            ON readings (dumper_id, ts DESC);

        CREATE TABLE IF NOT EXISTS alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            dumper_id TEXT,
            level TEXT NOT NULL,
            message TEXT NOT NULL,
            acknowledged INTEGER NOT NULL DEFAULT 0,
            acknowledged_by TEXT,
            acknowledged_at REAL
        );

        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS machine_health (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dumper_id TEXT NOT NULL,
            ts REAL NOT NULL,
            engine_hours REAL NOT NULL,
            vibration_mm_s REAL NOT NULL,
            oil_temp_c REAL NOT NULL,
            brake_wear_percent REAL NOT NULL,
            risk_score REAL NOT NULL,
            risk_level TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_health_dumper_ts
            ON machine_health (dumper_id, ts DESC);

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            level TEXT NOT NULL,
            channel TEXT NOT NULL,
            message TEXT NOT NULL,
            dumper_id TEXT
        );

        CREATE TABLE IF NOT EXISTS positions (
            dumper_id TEXT PRIMARY KEY,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            heading_deg REAL NOT NULL DEFAULT 0,
            updated_ts REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dumper_id TEXT NOT NULL,
            operator_username TEXT NOT NULL,
            shift_label TEXT NOT NULL,
            assigned_by TEXT NOT NULL,
            assigned_at REAL NOT NULL,
            active INTEGER NOT NULL DEFAULT 1
        );
        """
    )
    conn.commit()
    conn.close()


def upsert_dumper(dumper_id, rated_capacity_kg):
    conn = get_conn()
    conn.execute(
        "INSERT OR IGNORE INTO dumpers (id, rated_capacity_kg) VALUES (?, ?)",
        (dumper_id, rated_capacity_kg),
    )
    conn.commit()
    conn.close()


def insert_reading(dumper_id, weight_kg, fill_percent, status, confidence, connected=1):
    conn = get_conn()
    conn.execute(
        """INSERT INTO readings (dumper_id, ts, weight_kg, fill_percent, status, confidence, connected)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (dumper_id, time.time(), weight_kg, fill_percent, status, confidence, connected),
    )
    # keep the readings table bounded so the demo DB doesn't grow forever
    conn.execute(
        """DELETE FROM readings WHERE id IN (
               SELECT id FROM readings WHERE dumper_id = ?
               ORDER BY ts DESC LIMIT -1 OFFSET 500
           )""",
        (dumper_id,),
    )
    conn.commit()
    conn.close()


def insert_alert(dumper_id, level, message):
    conn = get_conn()
    conn.execute(
        "INSERT INTO alerts (ts, dumper_id, level, message) VALUES (?, ?, ?, ?)",
        (time.time(), dumper_id, level, message),
    )
    conn.commit()
    conn.close()


def latest_readings():
    conn = get_conn()
    rows = conn.execute(
        """SELECT r.* FROM readings r
           INNER JOIN (
               SELECT dumper_id, MAX(ts) AS max_ts FROM readings GROUP BY dumper_id
           ) latest ON r.dumper_id = latest.dumper_id AND r.ts = latest.max_ts
           ORDER BY r.dumper_id"""
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def history_for(dumper_id, limit=40):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM readings WHERE dumper_id = ? ORDER BY ts DESC LIMIT ?",
        (dumper_id, limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in reversed(rows)]


def recent_alerts(limit=30):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM alerts ORDER BY ts DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def acknowledge_alert(alert_id, username):
    conn = get_conn()
    cur = conn.execute(
        """UPDATE alerts SET acknowledged = 1, acknowledged_by = ?, acknowledged_at = ?
           WHERE id = ?""",
        (username, time.time(), alert_id),
    )
    conn.commit()
    updated = cur.rowcount
    row = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
    conn.close()
    return dict(row) if updated and row else None


def all_readings_since(start_ts):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM readings WHERE ts >= ? ORDER BY dumper_id, ts", (start_ts,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def alert_counts_since(start_ts):
    conn = get_conn()
    rows = conn.execute(
        "SELECT level, COUNT(*) as n FROM alerts WHERE ts >= ? GROUP BY level",
        (start_ts,),
    ).fetchall()
    conn.close()
    return {r["level"]: r["n"] for r in rows}


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

def create_user_if_missing(username, password_hash, role):
    conn = get_conn()
    conn.execute(
        "INSERT OR IGNORE INTO users (username, password_hash, role) VALUES (?, ?, ?)",
        (username, password_hash, role),
    )
    conn.commit()
    conn.close()


def get_user(username):
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    conn.close()
    return dict(row) if row else None


def list_users():
    conn = get_conn()
    rows = conn.execute("SELECT username, role FROM users ORDER BY username").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def create_user(username, password_hash, role):
    """Returns False if the username already exists."""
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
            (username, password_hash, role),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def delete_user(username):
    conn = get_conn()
    cur = conn.execute("DELETE FROM users WHERE username = ?", (username,))
    conn.commit()
    deleted = cur.rowcount
    conn.close()
    return bool(deleted)


def update_user_role(username, role):
    conn = get_conn()
    cur = conn.execute("UPDATE users SET role = ? WHERE username = ?", (role, username))
    conn.commit()
    updated = cur.rowcount
    conn.close()
    return bool(updated)


# ---------------------------------------------------------------------------
# Predictive maintenance
# ---------------------------------------------------------------------------

def insert_machine_health(dumper_id, engine_hours, vibration_mm_s, oil_temp_c,
                           brake_wear_percent, risk_score, risk_level):
    conn = get_conn()
    conn.execute(
        """INSERT INTO machine_health
           (dumper_id, ts, engine_hours, vibration_mm_s, oil_temp_c, brake_wear_percent, risk_score, risk_level)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (dumper_id, time.time(), engine_hours, vibration_mm_s, oil_temp_c,
         brake_wear_percent, risk_score, risk_level),
    )
    conn.execute(
        """DELETE FROM machine_health WHERE id IN (
               SELECT id FROM machine_health WHERE dumper_id = ?
               ORDER BY ts DESC LIMIT -1 OFFSET 300
           )""",
        (dumper_id,),
    )
    conn.commit()
    conn.close()


def latest_machine_health():
    conn = get_conn()
    rows = conn.execute(
        """SELECT h.* FROM machine_health h
           INNER JOIN (
               SELECT dumper_id, MAX(ts) AS max_ts FROM machine_health GROUP BY dumper_id
           ) latest ON h.dumper_id = latest.dumper_id AND h.ts = latest.max_ts
           ORDER BY h.dumper_id"""
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def machine_health_history(dumper_id, limit=40):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM machine_health WHERE dumper_id = ? ORDER BY ts DESC LIMIT ?",
        (dumper_id, limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in reversed(rows)]


# ---------------------------------------------------------------------------
# Notifications (simulated multi-channel dispatch)
# ---------------------------------------------------------------------------

def insert_notification(level, channel, message, dumper_id=None):
    conn = get_conn()
    conn.execute(
        "INSERT INTO notifications (ts, level, channel, message, dumper_id) VALUES (?, ?, ?, ?, ?)",
        (time.time(), level, channel, message, dumper_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    return dict(row)


def recent_notifications(limit=50):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM notifications ORDER BY ts DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# GPS positions
# ---------------------------------------------------------------------------

def upsert_position(dumper_id, lat, lon, heading_deg=0):
    conn = get_conn()
    conn.execute(
        """INSERT INTO positions (dumper_id, lat, lon, heading_deg, updated_ts)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(dumper_id) DO UPDATE SET
               lat = excluded.lat, lon = excluded.lon,
               heading_deg = excluded.heading_deg, updated_ts = excluded.updated_ts""",
        (dumper_id, lat, lon, heading_deg, time.time()),
    )
    conn.commit()
    conn.close()


def all_positions():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM positions ORDER BY dumper_id").fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Shift assignments
# ---------------------------------------------------------------------------

def create_assignment(dumper_id, operator_username, shift_label, assigned_by):
    conn = get_conn()
    conn.execute(
        "UPDATE assignments SET active = 0 WHERE dumper_id = ? AND active = 1",
        (dumper_id,),
    )
    conn.execute(
        """INSERT INTO assignments (dumper_id, operator_username, shift_label, assigned_by, assigned_at, active)
           VALUES (?, ?, ?, ?, ?, 1)""",
        (dumper_id, operator_username, shift_label, assigned_by, time.time()),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM assignments ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    return dict(row)


def list_assignments(active_only=True):
    conn = get_conn()
    query = "SELECT * FROM assignments"
    if active_only:
        query += " WHERE active = 1"
    query += " ORDER BY assigned_at DESC"
    rows = conn.execute(query).fetchall()
    conn.close()
    return [dict(r) for r in rows]
