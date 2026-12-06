"""Characterization of the upstream daemon at the recorded baseline."""

import copy
import unittest
from unittest import mock

from tests.daemon_loader import load_daemon


class DaemonCharacterizationTests(unittest.TestCase):
    def setUp(self):
        self.daemon = load_daemon()
        self.daemon.config_data = copy.deepcopy(self.daemon.DEFAULT_CONFIG)
        self.daemon.APP_STATE = "MONITOR"
        self.daemon.SYSTEM_MODE = "HIGHWAY"
        self.daemon.receiver_source = "simulated"
        self.daemon.receiver_status = "running"
        self.daemon.receiver = None
        self.daemon.tires = {}
        self.daemon.tx_characteristic = None
        self.persist = mock.patch.object(self.daemon, "persist_config").start()
        self.broadcast = mock.patch.object(self.daemon, "broadcast_telemetry").start()
        self.addCleanup(mock.patch.stopall)

    def test_default_profiles(self):
        self.assertEqual(self.daemon.config_data["active_profile"], "prado_150")
        self.assertEqual(
            set(self.daemon.config_data["profiles"]),
            {"prado_150", "subaru_sedan", "moto_dirt", "box_trailer"},
        )

    def test_reset_tire_data_uses_profile_sensor_mapping(self):
        with mock.patch.object(self.daemon.random, "uniform", return_value=0.0):
            self.daemon.reset_tire_data()
        self.assertEqual(self.daemon.tires["FL"]["sensor_id"], "04D3C1")
        self.assertEqual(self.daemon.tires["SP"]["sensor_id"], "04D3C5")
        self.assertEqual(self.daemon.tires["FL"]["psi"], 35.0)

    def test_profile_select_updates_active_profile_and_persists(self):
        self.daemon.handle_incoming_command("PROFILE:SELECT:subaru_sedan")
        self.assertEqual(self.daemon.config_data["active_profile"], "subaru_sedan")
        self.assertEqual(self.daemon.SYSTEM_MODE, "HIGHWAY")
        self.persist.assert_called_once_with()
        self.broadcast.assert_called_once_with()

    def test_sim_toggle_mode_skips_spare(self):
        with mock.patch.object(self.daemon.random, "uniform", return_value=0.0):
            self.daemon.reset_tire_data()
            self.daemon.handle_incoming_command("SIM:TOGGLE_MODE")
        self.assertEqual(self.daemon.SYSTEM_MODE, "OFFROAD")
        self.assertEqual(self.daemon.tires["FL"]["psi"], 18.0)
        self.assertEqual(self.daemon.tires["SP"]["psi"], 35.0)

    def test_wizard_cancel_returns_to_monitor(self):
        self.daemon.APP_STATE = "WIZARD"
        self.daemon.handle_incoming_command("WIZARD:CANCEL")
        self.assertEqual(self.daemon.APP_STATE, "MONITOR")


if __name__ == "__main__":
    unittest.main()
