"""Predictive maintenance engine.

A second, independent model from ai_load_classifier's load classifier —
trained once at startup (same pattern as ai_model.py) on synthetic sensor
histories to estimate a fleet health "risk score" from engine hours,
vibration, oil temperature, brake wear and recent load stress.

In a real deployment this would be retrained periodically against actual
work-order / failure history (a supervised regression against "hours
until next unplanned failure or service ticket"), instead of the
synthetic formula-based labels generated here.
"""

import numpy as np
from sklearn.ensemble import RandomForestRegressor

RANDOM_STATE = 7
RISK_LEVELS = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]


def _true_risk(engine_hours, vibration, oil_temp, brake_wear, load_ratio):
    """Ground-truth formula used only to generate synthetic training
    labels. Combines wear-and-tear factors that a maintenance engineer
    would flag: high engine hours since last service, elevated vibration
    (bearing/track wear), overheating, worn brakes, and sustained
    overload (load_ratio > 1.0). Calibrated so a machine in typical,
    healthy operating condition sits in the LOW/MEDIUM band, and only
    climbs into HIGH/CRITICAL when several wear factors compound."""
    r = (
        0.00004 * engine_hours
        + 0.05 * max(0.0, vibration - 3.0)
        + 0.006 * max(0.0, oil_temp - 90.0)
        + 0.004 * brake_wear
        + 0.25 * max(0.0, load_ratio - 1.0)
    )
    return float(np.clip(r, 0.0, 1.0))


def _generate_training_data(n=4000, seed=RANDOM_STATE):
    rng = np.random.default_rng(seed)
    engine_hours = rng.uniform(0, 12000, n)
    vibration = rng.uniform(0.5, 9.0, n)
    oil_temp = rng.uniform(60, 130, n)
    brake_wear = rng.uniform(0, 100, n)
    load_ratio = rng.uniform(0, 1.4, n)

    X = np.column_stack([engine_hours, vibration, oil_temp, brake_wear, load_ratio])
    y = np.array(
        [_true_risk(*row) + rng.normal(0, 0.02) for row in X]
    )
    y = np.clip(y, 0.0, 1.0)
    return X, y


def _level_for(score):
    if score >= 0.75:
        return "CRITICAL"
    if score >= 0.5:
        return "HIGH"
    if score >= 0.25:
        return "MEDIUM"
    return "LOW"


class MaintenanceModel:
    def __init__(self):
        X, y = _generate_training_data()
        self.model = RandomForestRegressor(
            n_estimators=150, max_depth=8, random_state=RANDOM_STATE
        )
        self.model.fit(X, y)

    def assess(self, engine_hours, vibration_mm_s, oil_temp_c, brake_wear_percent, load_ratio):
        features = np.array(
            [[engine_hours, vibration_mm_s, oil_temp_c, brake_wear_percent, load_ratio]]
        )
        score = float(np.clip(self.model.predict(features)[0], 0.0, 1.0))
        return round(score, 3), _level_for(score)


def recommended_action(risk_level):
    return {
        "LOW": "No action needed — continue normal duty cycle.",
        "MEDIUM": "Schedule inspection at next planned service window.",
        "HIGH": "Flag for priority maintenance within this shift.",
        "CRITICAL": "Pull from service now — inspect before further dispatch.",
    }[risk_level]


# module-level singleton — trained once when the app imports this module
model = MaintenanceModel()
