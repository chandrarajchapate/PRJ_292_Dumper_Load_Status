"""Fleet analytics engine.

Turns raw reading history into operational KPIs — utilization, completed
haul-cycle counts, and a blended efficiency score per dumper. This is the
"how well is the fleet performing" layer, distinct from dispatch.py's
"what should happen right now" layer and maintenance.py's "what's about
to break" layer.
"""

import datetime
from collections import defaultdict

import database


def _cycles_and_utilization(readings_sorted):
    """readings_sorted: one dumper's readings, ordered oldest -> newest."""
    cycles = 0
    prev_status = None
    productive = 0
    idle = 0
    overload_ticks = 0
    fills = []

    for r in readings_sorted:
        fills.append(r["fill_percent"])
        if r["status"] in ("OPTIMAL", "OVERLOADED"):
            productive += 1
        else:
            idle += 1
        if r["status"] == "OVERLOADED":
            overload_ticks += 1
        # A completed haul cycle: dumper returns to EMPTY after having
        # carried a load beforehand (i.e. it actually dumped something).
        if r["status"] == "EMPTY" and prev_status not in (None, "EMPTY"):
            cycles += 1
        prev_status = r["status"]

    total = productive + idle
    utilization = round(100 * productive / total, 1) if total else 0.0
    avg_fill = round(sum(fills) / len(fills), 1) if fills else 0.0
    overload_rate = round(100 * overload_ticks / total, 1) if total else 0.0

    return {
        "cycles": cycles,
        "utilization_percent": utilization,
        "avg_fill_percent": avg_fill,
        "overload_rate_percent": overload_rate,
        "readings": total,
    }


def _efficiency_score(stats):
    # Rewards utilization and cycle throughput, penalizes time spent
    # overloaded (equipment stress + safety risk outweighs raw throughput).
    score = (
        0.55 * stats["utilization_percent"]
        + 0.35 * min(100, stats["cycles"] * 8)
        - 0.6 * stats["overload_rate_percent"]
    )
    return round(max(0.0, min(100.0, score)), 1)


def fleet_summary(window_hours=8):
    start_ts = datetime.datetime.now().timestamp() - window_hours * 3600
    readings = database.all_readings_since(start_ts)

    by_dumper = defaultdict(list)
    for r in readings:
        by_dumper[r["dumper_id"]].append(r)

    dumpers = []
    for dumper_id, rs in sorted(by_dumper.items()):
        rs_sorted = sorted(rs, key=lambda r: r["ts"])
        stats = _cycles_and_utilization(rs_sorted)
        stats["dumper_id"] = dumper_id
        stats["efficiency_score"] = _efficiency_score(stats)
        dumpers.append(stats)

    dumpers.sort(key=lambda d: -d["efficiency_score"])

    fleet_avg_efficiency = (
        round(sum(d["efficiency_score"] for d in dumpers) / len(dumpers), 1)
        if dumpers
        else 0.0
    )
    fleet_total_cycles = sum(d["cycles"] for d in dumpers)
    fleet_avg_utilization = (
        round(sum(d["utilization_percent"] for d in dumpers) / len(dumpers), 1)
        if dumpers
        else 0.0
    )

    return {
        "window_hours": window_hours,
        "dumpers": dumpers,
        "fleet_avg_efficiency": fleet_avg_efficiency,
        "fleet_avg_utilization": fleet_avg_utilization,
        "fleet_total_cycles": fleet_total_cycles,
    }
