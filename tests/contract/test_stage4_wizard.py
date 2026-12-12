"""Receiver-driven pairing wizard tests."""

import copy
import unittest
from unittest import mock

from daemon.tpms_wizard import FirstUnassignedPolicy, LearnPolicy, PairingWizard
from tests.daemon_loader import load_daemon


def reading(sensor_id, psi=35.0):
    return {"sensor_id": sensor_id, "psi": psi, "temp_c": 24, "rssi": -60, "battery": "OK"}


class PairingWizardTests(unittest.TestCase):
    def test_candidate_requires_confirmation(self):
        wizard = PairingWizard("p", ["FL", "FR"], set(), FirstUnassignedPolicy())
        self.assertEqual(wizard.offer(reading("aaaaaa")), "AAAAAA")
        self.assertEqual(wizard.step, 0)
        self.assertEqual(wizard.bound, {})
        self.assertEqual(wizard.confirm(0), ("AAAAAA", "FL"))
        self.assertEqual(wizard.offer(reading("BBBBBB")), "BBBBBB")
        self.assertEqual(wizard.confirm(1), ("BBBBBB", "FR"))
        self.assertTrue(wizard.completed)
        self.assertEqual(wizard.result_sensors(), {"AAAAAA": "FL", "BBBBBB": "FR"})

    def test_skip_does_not_bind_the_wheel(self):
        wizard = PairingWizard("p", ["FL", "FR"], set(), FirstUnassignedPolicy())
        wizard.offer(reading("AAAAAA"))
        self.assertEqual(wizard.skip(0), "FL")
        self.assertEqual(wizard.bound, {})
        self.assertIsNone(wizard.candidate)
        self.assertEqual(wizard.current_wheel, "FR")

    def test_ignores_known_and_repeated_ids(self):
        wizard = PairingWizard("p", ["FL", "FR"], {"AAAAAA"}, FirstUnassignedPolicy())
        self.assertIsNone(wizard.offer(reading("AAAAAA")))
        self.assertEqual(wizard.offer(reading("BBBBBB")), "BBBBBB")
        self.assertEqual(wizard.confirm(0), ("BBBBBB", "FL"))
        self.assertIsNone(wizard.offer(reading("BBBBBB")))
        self.assertEqual(wizard.current_wheel, "FR")

    def test_policy_is_pluggable(self):
        class RejectAll(LearnPolicy):
            name = "reject_all"

            def accept(self, reading, context):
                return False

        wizard = PairingWizard("p", ["FL"], set(), RejectAll())
        self.assertIsNone(wizard.offer(reading("CCCCCC")))
        self.assertFalse(wizard.completed)

    def test_policy_receives_context(self):
        seen = []

        class Recording(LearnPolicy):
            name = "recording"

            def accept(self, reading, context):
                seen.append(context)
                return True

        wizard = PairingWizard("p", ["FL", "FR"], {"ZZZZZZ"}, Recording())
        wizard.offer(reading("CCCCCC"))
        self.assertEqual(seen[0]["wheel"], "FL")
        self.assertEqual(seen[0]["total_steps"], 2)
        self.assertIn("ZZZZZZ", seen[0]["assigned_ids"])

    def test_current_wheel_sensor_can_be_offered_again(self):
        wizard = PairingWizard(
            "p",
            ["FL", "FR"],
            {"AAAAAA"},
            FirstUnassignedPolicy(),
            existing_sensors={"AAAAAA": "FL"},
        )
        self.assertEqual(wizard.offer(reading("AAAAAA")), "AAAAAA")

    def test_base_policy_must_be_implemented(self):
        with self.assertRaises(NotImplementedError):
            LearnPolicy().accept(reading("AAAAAA"), {})


class DaemonWizardTests(unittest.TestCase):
    def setUp(self):
        self.daemon = load_daemon()
        self.daemon.config_data = copy.deepcopy(self.daemon.DEFAULT_CONFIG)
        self.daemon.config_status = "ok"
        self.daemon.APP_STATE = "MONITOR"
        self.persist = mock.patch.object(self.daemon, "persist_config", return_value=True).start()
        mock.patch.object(self.daemon, "broadcast_telemetry").start()
        self.addCleanup(mock.patch.stopall)

    def configure(self, source):
        self.daemon.configure_receiver(source)
        self.addCleanup(self.daemon.receiver.stop)

    def start(self, profile_id="moto_dirt"):
        response = self.daemon.execute_command("profile.wizard_start", {"id": profile_id}, "start")
        self.assertTrue(response["ok"])

    def propose(self, sensor_id):
        self.daemon.on_receiver_reading(reading(sensor_id))

    def step(self, command, step, command_id):
        payload = {"step": step, "session": self.daemon.wizard.session_id}
        response = self.daemon.execute_command(command, payload, command_id)
        self.assertTrue(response["ok"], response)
        return response

    def test_request_detect_not_supported_without_simulation(self):
        self.configure("none")
        self.start()
        response = self.daemon.execute_command("wizard.request_detect", {}, "w2")
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "NOT_SUPPORTED")

    def test_request_detect_requires_active_wizard(self):
        self.configure("simulated")
        response = self.daemon.execute_command("wizard.request_detect", {}, "w0")
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "WIZARD_INACTIVE")

    def test_simulated_wizard_confirms_each_wheel(self):
        self.configure("simulated")
        self.start()
        for step in range(2):
            self.assertTrue(self.daemon.execute_command("wizard.request_detect", {}, f"d{step}")["ok"])
            self.daemon.receiver.emit_once(self.daemon.on_receiver_reading)
            self.assertIsNotNone(self.daemon.wizard.candidate)
            self.step("wizard.confirm", step, f"c{step}")
        self.assertEqual(self.daemon.APP_STATE, "MONITOR")
        sensors = self.daemon.config_data["profiles"]["moto_dirt"]["sensors"]
        self.assertEqual(sorted(sensors.values()), ["FRONT", "REAR"])
        self.assertNotIn("02B2C1", sensors)
        self.persist.assert_called_once_with()

    def test_ongoing_telemetry_does_not_advance_the_wizard(self):
        self.configure("simulated")
        self.start("prado_150")
        self.daemon.receiver.emit_once(self.daemon.on_receiver_reading)
        self.assertEqual(self.daemon.APP_STATE, "WIZARD")
        self.assertEqual(self.daemon.wizard.step, 0)
        self.assertEqual(self.daemon.wizard.bound, {})

    def test_skip_preserves_existing_sensors(self):
        self.configure("simulated")
        self.daemon.config_data["profiles"]["moto_dirt"]["sensors"] = {
            "AAAAAA": "FRONT",
            "BBBBBB": "REAR",
        }
        before = copy.deepcopy(self.daemon.config_data)
        self.start()
        self.step("wizard.skip", 0, "s0")
        self.step("wizard.skip", 1, "s1")
        self.assertEqual(self.daemon.APP_STATE, "MONITOR")
        self.assertEqual(self.daemon.config_data, before)
        self.persist.assert_not_called()

    def test_skip_one_wheel_preserves_the_other(self):
        self.configure("simulated")
        self.daemon.config_data["profiles"]["moto_dirt"]["sensors"] = {
            "AAAAAA": "FRONT",
            "BBBBBB": "REAR",
        }
        self.start()
        self.propose("111111")
        self.step("wizard.skip", 0, "s0")
        self.propose("222222")
        self.step("wizard.confirm", 1, "c1")
        sensors = self.daemon.config_data["profiles"]["moto_dirt"]["sensors"]
        self.assertEqual(sensors, {"AAAAAA": "FRONT", "222222": "REAR"})
        self.persist.assert_called_once_with()

    def test_save_failure_rolls_back_wizard_result(self):
        self.configure("simulated")
        self.persist.return_value = False
        before = copy.deepcopy(self.daemon.config_data["profiles"]["moto_dirt"]["sensors"])
        self.start()
        self.propose("111111")
        self.step("wizard.confirm", 0, "c0")
        self.propose("222222")
        response = self.daemon.execute_command(
            "wizard.confirm",
            {"step": 1, "session": self.daemon.wizard.session_id},
            "c1",
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "SAVE_FAILED")
        self.assertEqual(self.daemon.config_data["profiles"]["moto_dirt"]["sensors"], before)
        self.assertEqual(self.daemon.wizard_error, "SAVE_FAILED")
        self.assertEqual(self.daemon.APP_STATE, "WIZARD")

    def test_wizard_cancel_clears_session(self):
        self.configure("simulated")
        self.start()
        self.daemon.execute_command("wizard.cancel", {}, "w2")
        self.assertIsNone(self.daemon.wizard)
        self.daemon.on_receiver_reading(reading("333333"))
        self.persist.assert_not_called()

    def enter_offroad(self):
        self.configure("none")
        self.assertTrue(self.daemon.execute_command("mode.toggle", {}, "m-on")["ok"])
        self.assertEqual(self.daemon.SYSTEM_MODE, "OFFROAD")

    def test_disabling_offroad_returns_to_highway(self):
        self.enter_offroad()
        response = self.daemon.execute_command(
            "profile.thresholds",
            {"id": "prado_150", "thresholds": {"offroad_enabled": False}},
            "t-off",
        )
        self.assertTrue(response["ok"])
        self.assertEqual(self.daemon.SYSTEM_MODE, "HIGHWAY")

    def test_creating_a_profile_returns_to_highway(self):
        self.enter_offroad()
        payload = copy.deepcopy(self.daemon.DEFAULT_CONFIG["profiles"]["subaru_sedan"])
        payload["id"] = "new_car"
        payload["sensors"] = {}
        self.assertTrue(self.daemon.execute_command("profile.create", payload, "c1")["ok"])
        self.assertEqual(self.daemon.SYSTEM_MODE, "HIGHWAY")

    def test_deleting_the_active_profile_returns_to_highway(self):
        self.enter_offroad()
        response = self.daemon.execute_command("profile.delete", {"id": "prado_150"}, "d1")
        self.assertTrue(response["ok"])
        self.assertEqual(self.daemon.SYSTEM_MODE, "HIGHWAY")

    def test_failed_save_keeps_offroad_and_profile(self):
        self.enter_offroad()
        self.persist.return_value = False
        response = self.daemon.execute_command("profile.delete", {"id": "prado_150"}, "d2")
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "SAVE_FAILED")
        self.assertIn("prado_150", self.daemon.config_data["profiles"])

    def test_wizard_error_is_cleared_on_start_and_sequence_advances(self):
        self.configure("simulated")
        self.persist.return_value = False
        self.start("moto_dirt")
        self.propose("111111")
        self.step("wizard.confirm", 0, "e0")
        self.propose("222222")
        self.daemon.execute_command(
            "wizard.confirm",
            {"step": 1, "session": self.daemon.wizard.session_id},
            "e1",
        )
        self.assertEqual(self.daemon.wizard_error, "SAVE_FAILED")
        failed_seq = self.daemon.wizard_error_seq
        self.persist.return_value = True
        self.start("moto_dirt")
        self.assertIsNone(self.daemon.wizard_error)
        self.assertGreater(self.daemon.wizard_error_seq, failed_seq)

    def test_repeated_identical_wizard_errors_get_new_sequence_numbers(self):
        self.configure("simulated")
        self.persist.return_value = False
        seqs = []
        for attempt in range(2):
            self.start("moto_dirt")
            self.propose(f"{attempt}11111")
            self.step("wizard.confirm", 0, f"r{attempt}a")
            self.propose(f"{attempt}22222")
            self.daemon.execute_command(
                "wizard.confirm",
                {"step": 1, "session": self.daemon.wizard.session_id},
                f"r{attempt}b",
            )
            self.assertEqual(self.daemon.wizard_error, "SAVE_FAILED")
            seqs.append(self.daemon.wizard_error_seq)
        self.assertLess(seqs[0], seqs[1])

    def test_mode_toggle_no_longer_fabricates_pressure(self):
        self.configure("none")
        response = self.daemon.execute_command("mode.toggle", {}, "m1")
        self.assertTrue(response["ok"])
        self.assertTrue(all(tire["psi"] is None for tire in self.daemon.tires.values()))


if __name__ == "__main__":
    unittest.main()
