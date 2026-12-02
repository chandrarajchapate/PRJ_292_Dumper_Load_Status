"""Simulates dumper sensor telemetry (load-cell weight + camera/LiDAR fill
estimate + GPS + engine health sensors). In production this thread would
be replaced by an MQTT/AWS IoT Core subscriber receiving readings from
real dumpers — everything downstream (AI classification, DB storage,
alerting, predictive maintenance, dispatch, API) stays the same."""

import math
import random
import threading
import time

import database
import maintenance
import notifications
from ai_model import classifier

RATED_CAPACITY_KG = 60000
DUMPER_IDS = ["DMP-101", "DMP-104", "DMP-108", "DMP-112", "DMP-117", "DMP-121"]

# A synthetic mine-site bounding box used purely to place dumpers on the
# fleet map — swap for real GPS ingest in a field deployment.
SITE_LAT_MIN, SITE_LAT_MAX = -23.706, -23.694
SITE_LON_MIN, SITE_LON_MAX = 133.864, 133.882


def _lerp(a, b, t):
    return a + (b - a) * t


class DumperState:
    def __init__(self, dumper_id, index, speed):
        self.id = dumper_id
        self.index = index
        self.phase = "loading"
        self.weight_kg = 0.0
        self.fill_percent = 0.0
        self.speed = speed
        self.connected = True
        self.last_status = None
        self.last_risk_level = "LOW"
        self.haul_progress = 0.0

        # Predictive-maintenance telemetry, seeded with variety so a demo
        # naturally has some machines further into their service interval
        # than others (most healthy, a couple already trending upward).
        self.engine_hours = random.uniform(300, 7000)
        self.vibration_baseline = random.uniform(1.0, 2.2)
        self.brake_wear = random.uniform(5, 45)

        # Fixed loading/dump waypoints for this dumper, spread across the
        # synthetic pit so the fleet map shows a believable haul pattern.
        self.loading_point = (
            SITE_LAT_MIN + 0.003 + (index % 3) * 0.0015,
            SITE_LON_MIN + 0.002 + (index // 3) * 0.006,
        )
        self.dump_point = (
            SITE_LAT_MAX - 0.002 - (index % 3) * 0.0015,
            SITE_LON_MAX - 0.003 - (index // 3) * 0.006,
        )


def _step(d: DumperState):
    fill_step = 6.5 * d.speed

    if d.phase == "loading":
        d.fill_percent = min(112, d.fill_percent + fill_step * (0.6 + random.random() * 0.7))
        d.weight_kg = (d.fill_percent / 100) * RATED_CAPACITY_KG
        if d.fill_percent >= 85 + random.random() * 20:
            d.phase = "hauling"
            d.haul_progress = 0.0
    elif d.phase == "hauling":
        d.weight_kg += (random.random() - 0.5) * 200
        d.haul_progress = min(1.0, d.haul_progress + 0.10 * d.speed)
        if d.haul_progress >= 1.0 and random.random() < 0.35:
            d.phase = "dumping"
    elif d.phase == "dumping":
        d.fill_percent = max(0, d.fill_percent - fill_step * 1.8)
        d.weight_kg = (d.fill_percent / 100) * RATED_CAPACITY_KG
        if d.fill_percent <= 1:
            d.fill_percent = 0
            d.weight_kg = 0
            d.phase = "loading"
            d.haul_progress = 0.0


def _update_position(d: DumperState):
    lat0, lon0 = d.loading_point
    lat1, lon1 = d.dump_point
    jitter = 0.0002

    if d.phase == "loading":
        lat, lon = lat0, lon0
    elif d.phase == "dumping":
        lat, lon = lat1, lon1
    else:  # hauling — interpolate along the haul road
        lat = _lerp(lat0, lat1, d.haul_progress)
        lon = _lerp(lon0, lon1, d.haul_progress)

    lat += random.uniform(-jitter, jitter)
    lon += random.uniform(-jitter, jitter)
    heading = math.degrees(math.atan2(lon1 - lon0, lat1 - lat0)) % 360
    if d.phase == "dumping":
        heading = (heading + 180) % 360  # returning trip

    database.upsert_position(d.id, round(lat, 6), round(lon, 6), round(heading, 1))


def _update_machine_health(d: DumperState, interval_seconds):
    load_ratio = d.weight_kg / RATED_CAPACITY_KG

    d.engine_hours += (interval_seconds / 3600) * (1.0 if d.connected else 0.0)

    phase_load = 0.9 if d.phase == "hauling" else (0.3 if d.phase == "loading" else 0.6)
    vibration = d.vibration_baseline + phase_load + (2.2 if load_ratio > 1.0 else 0.0)
    vibration += random.uniform(-0.15, 0.15)

    oil_temp = 65 + 35 * min(1.3, load_ratio) + min(15, d.engine_hours / 1000)
    oil_temp += random.uniform(-1.5, 1.5)

    d.brake_wear += 0.008 + (0.05 if d.phase == "dumping" else 0.0) + (0.03 if load_ratio > 1.0 else 0.0)
    d.brake_wear = min(100.0, d.brake_wear)

    risk_score, risk_level = maintenance.model.assess(
        d.engine_hours, vibration, oil_temp, d.brake_wear, load_ratio
    )

    database.insert_machine_health(
        d.id,
        round(d.engine_hours, 1),
        round(vibration, 2),
        round(oil_temp, 1),
        round(d.brake_wear, 1),
        risk_score,
        risk_level,
    )

    severity_rank = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
    if severity_rank[risk_level] > severity_rank.get(d.last_risk_level, 0):
        if risk_level == "CRITICAL":
            msg = f"{d.id} predictive maintenance: CRITICAL risk ({risk_score:.0%}) — {maintenance.recommended_action(risk_level)}"
            database.insert_alert(d.id, "critical", msg)
            notifications.notify("critical", msg, dumper_id=d.id)
        elif risk_level == "HIGH":
            msg = f"{d.id} predictive maintenance: HIGH risk ({risk_score:.0%}) — {maintenance.recommended_action(risk_level)}"
            database.insert_alert(d.id, "warn", msg)
            notifications.notify("warn", msg, dumper_id=d.id)
    d.last_risk_level = risk_level


def run_simulator(stop_event: threading.Event, interval_seconds=2.0):
    """Runs forever in a background thread until stop_event is set."""
    states = {
        dumper_id: DumperState(dumper_id, i, speed=0.9 + (i % 3) * 0.18)
        for i, dumper_id in enumerate(DUMPER_IDS)
    }
    for dumper_id in DUMPER_IDS:
        database.upsert_dumper(dumper_id, RATED_CAPACITY_KG)

    while not stop_event.is_set():
        for d in states.values():
            # rare simulated connectivity drop / recovery, same as a real
            # fleet occasionally losing uplink to the cloud ingestion layer
            if d.connected and random.random() < 0.006:
                d.connected = False
                msg = f"{d.id} lost cloud link — retrying uplink"
                database.insert_alert(d.id, "warn", msg)
                notifications.notify("warn", msg, dumper_id=d.id)
            elif not d.connected:
                if random.random() < 0.4:
                    d.connected = True
                    database.insert_alert(d.id, "info", f"{d.id} reconnected — telemetry resumed")
                else:
                    continue

            _step(d)
            status, confidence = classifier.classify(d.weight_kg, RATED_CAPACITY_KG, d.fill_percent)

            database.insert_reading(
                d.id, round(d.weight_kg, 1), round(d.fill_percent, 1), status, confidence, connected=1
            )
            _update_position(d)
            _update_machine_health(d, interval_seconds)

            if status != d.last_status:
                if status == "OVERLOADED":
                    msg = f"{d.id} OVERLOADED — {round(d.fill_percent)}% capacity"
                    database.insert_alert(d.id, "critical", msg)
                    notifications.notify("critical", msg, dumper_id=d.id)
                elif status == "OPTIMAL" and d.last_status == "UNDER_LOADED":
                    database.insert_alert(d.id, "success", f"{d.id} reached optimal load — ready to dispatch")
                d.last_status = status

        time.sleep(interval_seconds)


def start_background_simulator():
    stop_event = threading.Event()
    thread = threading.Thread(target=run_simulator, args=(stop_event,), daemon=True)
    thread.start()
    return thread, stop_event
