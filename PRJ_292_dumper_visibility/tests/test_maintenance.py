import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from maintenance import MaintenanceModel, RISK_LEVELS, recommended_action


class TestMaintenanceModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = MaintenanceModel()

    def test_low_wear_machine_is_low_risk(self):
        score, level = self.model.assess(
            engine_hours=200, vibration_mm_s=1.2, oil_temp_c=70,
            brake_wear_percent=5, load_ratio=0.6,
        )
        self.assertEqual(level, "LOW")
        self.assertLess(score, 0.25)

    def test_heavily_worn_overloaded_machine_is_high_risk(self):
        score, level = self.model.assess(
            engine_hours=11500, vibration_mm_s=8.5, oil_temp_c=128,
            brake_wear_percent=95, load_ratio=1.3,
        )
        self.assertIn(level, ("HIGH", "CRITICAL"))
        self.assertGreater(score, 0.5)

    def test_risk_level_always_valid(self):
        for engine_hours, vibration, oil_temp, brake_wear, load_ratio in [
            (0, 0.5, 60, 0, 0), (6000, 4, 100, 50, 0.9), (12000, 9, 130, 100, 1.4)
        ]:
            score, level = self.model.assess(engine_hours, vibration, oil_temp, brake_wear, load_ratio)
            self.assertIn(level, RISK_LEVELS)
            self.assertGreaterEqual(score, 0.0)
            self.assertLessEqual(score, 1.0)

    def test_recommended_action_covers_every_level(self):
        for level in RISK_LEVELS:
            self.assertIsInstance(recommended_action(level), str)
            self.assertTrue(len(recommended_action(level)) > 0)


if __name__ == "__main__":
    unittest.main()
