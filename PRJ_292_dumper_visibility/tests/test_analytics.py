import os
import sys
import time
import unittest

TEST_DB = None


def _setup_env():
    import tempfile
    global TEST_DB
    TEST_DB = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
    os.environ["PRJ292_DB_PATH"] = TEST_DB


_setup_env()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database
import analytics


class TestFleetAnalytics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        database.init_db()
        database.upsert_dumper("DMP-A1", 60000)
        now = time.time()

        # Simulate one dumper doing two complete haul cycles: EMPTY -> ...
        # -> OPTIMAL -> EMPTY -> ... -> OPTIMAL -> EMPTY.
        sequence = [
            "EMPTY", "UNDER_LOADED", "OPTIMAL", "OPTIMAL", "EMPTY",
            "UNDER_LOADED", "OVERLOADED", "EMPTY",
        ]
        for i, status in enumerate(sequence):
            conn = database.get_conn()
            conn.execute(
                """INSERT INTO readings (dumper_id, ts, weight_kg, fill_percent, status, confidence, connected)
                   VALUES (?, ?, ?, ?, ?, ?, 1)""",
                ("DMP-A1", now - 3600 + i * 10, 40000, 70, status, 0.9),
            )
            conn.commit()
            conn.close()

    @classmethod
    def tearDownClass(cls):
        try:
            os.remove(TEST_DB)
        except OSError:
            pass

    def test_counts_completed_cycles(self):
        summary = analytics.fleet_summary(window_hours=8)
        dumper = next(d for d in summary["dumpers"] if d["dumper_id"] == "DMP-A1")
        self.assertEqual(dumper["cycles"], 2)

    def test_efficiency_score_in_range(self):
        summary = analytics.fleet_summary(window_hours=8)
        dumper = next(d for d in summary["dumpers"] if d["dumper_id"] == "DMP-A1")
        self.assertGreaterEqual(dumper["efficiency_score"], 0)
        self.assertLessEqual(dumper["efficiency_score"], 100)

    def test_fleet_totals_present(self):
        summary = analytics.fleet_summary(window_hours=8)
        self.assertIn("fleet_avg_efficiency", summary)
        self.assertIn("fleet_total_cycles", summary)
        self.assertGreaterEqual(summary["fleet_total_cycles"], 2)

    def test_empty_window_returns_empty_list(self):
        summary = analytics.fleet_summary(window_hours=0.0000001)
        self.assertEqual(summary["dumpers"], [])
        self.assertEqual(summary["fleet_avg_efficiency"], 0.0)


if __name__ == "__main__":
    unittest.main()
