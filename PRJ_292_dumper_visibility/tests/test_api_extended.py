import os
import sys
import tempfile
import unittest

TEST_DB = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
os.environ["PRJ292_DB_PATH"] = TEST_DB
os.environ["PRJ292_SECRET"] = "test-secret-extended"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database
from werkzeug.security import generate_password_hash
import app as app_module


class TestExtendedApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        database.init_db()
        database.create_user_if_missing("operator", generate_password_hash("operator123"), "shovel_operator")
        database.create_user_if_missing("supervisor", generate_password_hash("supervisor123"), "supervisor")
        database.create_user_if_missing("admin", generate_password_hash("admin123"), "admin")

        database.upsert_dumper("DMP-EXT", 60000)
        database.insert_reading("DMP-EXT", 45000, 80, "OPTIMAL", 0.97, connected=1)
        database.insert_machine_health("DMP-EXT", 500, 2.0, 80, 20, 0.15, "LOW")
        database.upsert_position("DMP-EXT", -23.7, 133.87, 45)

        cls.client = app_module.app.test_client()

    @classmethod
    def tearDownClass(cls):
        try:
            os.remove(TEST_DB)
        except OSError:
            pass

    def _token(self, username, password):
        res = self.client.post("/api/login", json={"username": username, "password": password})
        return res.get_json()["token"]

    def _auth(self, username, password):
        return {"Authorization": f"Bearer {self._token(username, password)}"}

    # --- Maintenance ---------------------------------------------------

    def test_maintenance_endpoint_returns_risk_and_action(self):
        res = self.client.get("/api/maintenance", headers=self._auth("operator", "operator123"))
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(any(d["dumper_id"] == "DMP-EXT" for d in data))
        row = next(d for d in data if d["dumper_id"] == "DMP-EXT")
        self.assertEqual(row["risk_level"], "LOW")
        self.assertIn("recommended_action", row)

    # --- Analytics -------------------------------------------------------

    def test_analytics_endpoint_returns_summary(self):
        res = self.client.get("/api/analytics/fleet?hours=8", headers=self._auth("operator", "operator123"))
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIn("fleet_avg_efficiency", data)
        self.assertIn("dumpers", data)

    # --- Positions ---------------------------------------------------

    def test_positions_endpoint(self):
        res = self.client.get("/api/positions", headers=self._auth("operator", "operator123"))
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIn("site_bounds", data)
        self.assertTrue(any(p["dumper_id"] == "DMP-EXT" for p in data["positions"]))

    # --- Notifications ---------------------------------------------------

    def test_notifications_requires_supervisor(self):
        res = self.client.get("/api/notifications", headers=self._auth("operator", "operator123"))
        self.assertEqual(res.status_code, 403)

        res2 = self.client.get("/api/notifications", headers=self._auth("supervisor", "supervisor123"))
        self.assertEqual(res2.status_code, 200)

    # --- CSV export ---------------------------------------------------

    def test_csv_report_requires_supervisor_and_is_csv(self):
        res = self.client.get("/api/reports/shift.csv", headers=self._auth("supervisor", "supervisor123"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.mimetype, "text/csv")
        self.assertIn(b"dumper_id", res.data)

    # --- Assignments ---------------------------------------------------

    def test_operator_cannot_create_assignment(self):
        res = self.client.post(
            "/api/assignments",
            json={"dumper_id": "DMP-EXT", "operator_username": "operator"},
            headers=self._auth("operator", "operator123"),
        )
        self.assertEqual(res.status_code, 403)

    def test_supervisor_can_create_assignment(self):
        res = self.client.post(
            "/api/assignments",
            json={"dumper_id": "DMP-EXT", "operator_username": "operator", "shift_label": "Night Shift"},
            headers=self._auth("supervisor", "supervisor123"),
        )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.get_json()["operator_username"], "operator")

        listed = self.client.get("/api/assignments", headers=self._auth("operator", "operator123"))
        self.assertTrue(any(a["dumper_id"] == "DMP-EXT" for a in listed.get_json()))

    # --- Admin user management ---------------------------------------------------

    def test_non_admin_cannot_manage_users(self):
        res = self.client.get("/api/users", headers=self._auth("supervisor", "supervisor123"))
        self.assertEqual(res.status_code, 403)

    def test_admin_can_create_list_and_delete_user(self):
        admin_headers = self._auth("admin", "admin123")

        res = self.client.post(
            "/api/users",
            json={"username": "newop", "password": "newop123", "role": "shovel_operator"},
            headers=admin_headers,
        )
        self.assertEqual(res.status_code, 201)

        listed = self.client.get("/api/users", headers=admin_headers)
        self.assertTrue(any(u["username"] == "newop" for u in listed.get_json()))

        role_change = self.client.patch(
            "/api/users/newop/role", json={"role": "supervisor"}, headers=admin_headers
        )
        self.assertEqual(role_change.status_code, 200)
        self.assertEqual(role_change.get_json()["role"], "supervisor")

        deleted = self.client.delete("/api/users/newop", headers=admin_headers)
        self.assertEqual(deleted.status_code, 200)

    def test_admin_cannot_delete_self(self):
        admin_headers = self._auth("admin", "admin123")
        res = self.client.delete("/api/users/admin", headers=admin_headers)
        self.assertEqual(res.status_code, 400)

    def test_create_user_rejects_short_password(self):
        admin_headers = self._auth("admin", "admin123")
        res = self.client.post(
            "/api/users",
            json={"username": "shortpw", "password": "123", "role": "shovel_operator"},
            headers=admin_headers,
        )
        self.assertEqual(res.status_code, 400)


if __name__ == "__main__":
    unittest.main()
