"""Stage 4 monitoring-state and alert tests."""

import unittest

from daemon.tpms_config import default_config
from daemon.tpms_state import (
    apply_reading,
    compute_reasons,
    new_tire_state,
    new_tires_for_profile,
    primary_reason,
    snapshot_tires,
)


class Stage4StateTests(unittest.TestCase):
    def setUp(self):
        self.config = default_config()
        self.thresholds = self.config["profiles"]["prado_150"]["thresholds"]

    def reasons(self, tire, mode="HIGHWAY", source="simulated", receiver_status="running", now=101.0):
        return compute_reasons(tire, self.thresholds, mode, source, receiver_status, now, 10.0)

    def test_no_receiver_is_no_data(self):
        tire = new_tire_state("04D3C1")
        self.assertEqual(self.reasons(tire, source="none"), ["NO_DATA"])

    def test_low_pressure_boundary(self):
        tire = new_tire_state("04D3C1")
        tire.update({"psi": 28.0, "temp": 24, "last_seen_mono": 100.0})
        self.assertEqual(self.reasons(tire), ["LOW_PRESSURE"])

    def test_check_pressure_boundary(self):
        tire = new_tire_state("04D3C1")
        tire.update({"psi": 31.0, "temp": 24, "last_seen_mono": 100.0})
        self.assertEqual(self.reasons(tire), ["CHECK_PRESSURE"])

    def test_high_temperature(self):
        tire = new_tire_state("04D3C1")
        tire.update({"psi": 35.0, "temp": 75, "last_seen_mono": 100.0})
        self.assertEqual(self.reasons(tire), ["HIGH_TEMPERATURE"])

    def test_stale_reading(self):
        tire = new_tire_state("04D3C1")
        tire.update({"psi": 35.0, "temp": 24, "last_seen_mono": 0.0})
        self.assertEqual(self.reasons(tire, now=100.0), ["STALE"])

    def test_offroad_uses_trail_floor(self):
        tire = new_tire_state("04D3C1")
        tire.update({"psi": 12.0, "temp": 24, "last_seen_mono": 100.0})
        self.assertEqual(self.reasons(tire, mode="OFFROAD"), ["LOW_PRESSURE"])

    def test_offroad_mode_with_offroad_disabled_keeps_highway_alerts(self):
        self.thresholds = dict(self.thresholds, offroad_enabled=False)
        tire = new_tire_state("04D3C1")
        tire.update({"psi": 0.0, "temp": 24, "last_seen_mono": 100.0})
        self.assertEqual(self.reasons(tire, mode="OFFROAD"), ["LOW_PRESSURE"])
        tire["psi"] = 31.0
        self.assertEqual(self.reasons(tire, mode="OFFROAD"), ["CHECK_PRESSURE"])

    def test_battery_enum_is_kept_and_unknown_values_are_unavailable(self):
        tires = new_tires_for_profile(self.config)
        for value, expected in (("OK", "OK"), ("LOW", "LOW"), (None, None), ("weird", None), (3.1, None)):
            apply_reading(tires, self.config, "04D3C1", 35.0, battery=value, now_mono=1.0)
            self.assertEqual(tires["FL"]["battery"], expected, value)

    def test_receiver_fault_is_a_reason(self):
        tire = new_tire_state("04D3C1")
        reasons = self.reasons(tire, receiver_status="fault")
        self.assertIn("RECEIVER_FAULT", reasons)
        self.assertEqual(primary_reason(reasons), "RECEIVER_FAULT")

    def test_apply_reading_to_mapped_wheel(self):
        tires = new_tires_for_profile(self.config)
        applied = apply_reading(
            tires,
            self.config,
            "04d3c1",
            34.5,
            temp_c=25,
            rssi=-70,
            battery="OK",
            now_wall=1000.0,
            now_mono=50.0,
        )
        self.assertTrue(applied)
        self.assertEqual(tires["FL"]["psi"], 34.5)
        self.assertEqual(tires["FL"]["sensor_id"], "04D3C1")
        self.assertEqual(tires["FL"]["last_seen_mono"], 50.0)

    def test_unknown_and_invalid_readings_are_ignored(self):
        tires = new_tires_for_profile(self.config)
        self.assertFalse(apply_reading(tires, self.config, "FFFFFF", 30.0))
        self.assertFalse(apply_reading(tires, self.config, "04D3C1", -1.0))
        self.assertFalse(apply_reading(tires, self.config, "04D3C1", 50.1))
        self.assertFalse(apply_reading(tires, self.config, "04D3C1", float("nan")))

    def test_snapshot_contains_reasons_and_freshness(self):
        tires = new_tires_for_profile(self.config)
        apply_reading(tires, self.config, "04D3C1", 35.0, 24, now_wall=1000.0, now_mono=100.0)
        snapshot = snapshot_tires(
            tires,
            self.config,
            "HIGHWAY",
            "simulated",
            "running",
            now_wall=1005.0,
            now_mono=101.0,
            stale_after=10.0,
        )
        self.assertEqual(snapshot["FL"]["last_seen_sec"], 5)
        self.assertEqual(snapshot["FL"]["primary"], "OK")
        self.assertIn("reasons", snapshot["FL"])
        self.assertIsNone(snapshot["FR"]["psi"])
        self.assertEqual(snapshot["FR"]["primary"], "NO_DATA")


if __name__ == "__main__":
    unittest.main()
