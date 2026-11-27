import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "daemon"))
import tpms_core
import tuning


class TestPairingWizard(unittest.TestCase):
    def _send(self, eng, sid, psi, now, rssi=-50.0, temp=25.0):
        return eng.on_tpms_frame(
            {"type": "TPMS", "model": "Toyota", "id": sid, "pressure_PSI": psi, "temperature_C": temp, "rssi": rssi},
            now=now,
        )

    def test_case_a_wakes_mid_bleed(self):
        eng = tpms_core.TpmsEngine()
        eng.handle_command("PROFILE:WIZARD:START:lc150", now=1000.0)
        pressures = [33.75, 33.25, 32.75] + [32.5] * 7
        t = 1002.0
        for p in pressures:
            self._send(eng, "AAAAAAAA", p, now=t)
            t += 2.0
        cands = eng.wizard.candidates(now=t)
        self.assertEqual(len(cands), 1)
        self.assertTrue(cands[0]["qualified"])
        self.assertTrue(cands[0]["proposed"])
        self.assertAlmostEqual(cands[0]["drop_psi"], 1.25)

    def test_case_b_wakes_at_end(self):
        eng = tpms_core.TpmsEngine()
        eng.handle_command("PROFILE:WIZARD:START:lc150", now=1000.0)
        t = 1002.0
        for _ in range(10):
            self._send(eng, "BBBBBBBB", 32.5, now=t)
            t += 2.0
        cands = eng.wizard.candidates(now=t)
        self.assertEqual(len(cands), 1)
        self.assertTrue(cands[0]["woke_from_silence"])
        self.assertTrue(cands[0]["qualified"])
        self.assertTrue(cands[0]["proposed"])

    def test_case_c_slow_bleed(self):
        eng = tpms_core.TpmsEngine()
        eng.handle_command("PROFILE:WIZARD:START:lc150", now=1000.0)
        t = 1002.0
        p = 34.5
        while p >= 31.0:
            self._send(eng, "CCCCCCCC", p, now=t)
            p -= 0.5
            t += 2.0
        cands = eng.wizard.candidates(now=t)
        self.assertTrue(cands[0]["qualified"])
        self.assertTrue(cands[0]["proposed"])

    def test_neighbour_steady_not_qualified(self):
        eng = tpms_core.TpmsEngine()
        # Neighbour heard every 60s for 10 min before wizard starts
        for i in range(10):
            self._send(eng, "99999999", 35.0, now=100.0 + i * 60.0, rssi=-40.0)
        eng.handle_command("PROFILE:WIZARD:START:lc150", now=680.0)
        self._send(eng, "99999999", 35.0, now=700.0, rssi=-40.0)
        self._send(eng, "99999999", 35.0, now=760.0, rssi=-40.0)

        # Case A sensor
        t = 762.0
        for p in [33.75, 33.25, 32.75, 32.5]:
            self._send(eng, "AAAAAAAA", p, now=t, rssi=-55.0)
            t += 2.0

        cands = eng.wizard.candidates(now=t)
        by_id = {c["sensor_id"]: c for c in cands}
        self.assertTrue(by_id["AAAAAAAA"]["proposed"])
        self.assertFalse(by_id["99999999"]["qualified"])
        self.assertFalse(by_id["99999999"]["proposed"])

    def test_single_transmission_deduplicated(self):
        eng = tpms_core.TpmsEngine()
        eng.handle_command("PROFILE:WIZARD:START:lc150", now=1000.0)
        self._send(eng, "DDDDDDDD", 33.0, now=1002.0)
        self._send(eng, "DDDDDDDD", 33.0, now=1002.1)
        self._send(eng, "DDDDDDDD", 33.0, now=1002.25)
        cands = eng.wizard.candidates(now=1003.0)
        self.assertEqual(cands[0]["frames"], 1)
        self.assertFalse(cands[0]["qualified"])

    def test_race_across_step_boundary(self):
        eng = tpms_core.TpmsEngine()
        eng.handle_command("PROFILE:WIZARD:START:lc150", now=1000.0)
        self._send(eng, "11111111", 34.0, now=1002.0)
        self._send(eng, "11111111", 33.0, now=1004.0)
        # FR bled 20s before FL is confirmed
        self._send(eng, "22222222", 34.0, now=1010.0)
        self._send(eng, "22222222", 32.5, now=1012.0)
        eng.handle_command("WIZARD:CONFIRM:11111111", now=1030.0)
        cands = eng.wizard.candidates(now=1030.0)
        self.assertEqual(cands[0]["sensor_id"], "22222222")
        self.assertTrue(cands[0]["proposed"])

    def test_confirm_unqualified_and_reject(self):
        eng = tpms_core.TpmsEngine()
        eng.handle_command("PROFILE:WIZARD:START:lc150", now=1000.0)
        self._send(eng, "11111111", 34.0, now=1002.0)
        self._send(eng, "22222222", 34.0, now=1004.0)
        self._send(eng, "22222222", 32.0, now=1006.0)
        eng.handle_command("WIZARD:REJECT:22222222", now=1007.0)
        cands = eng.wizard.candidates(now=1008.0)
        self.assertEqual([c["sensor_id"] for c in cands], ["11111111"])
        self.assertFalse(cands[0]["qualified"])
        ack, _ = eng.handle_command("WIZARD:CONFIRM:11111111", now=1009.0)
        self.assertTrue(ack["ok"])
        self.assertEqual(eng.wizard.bonded["11111111"], "FL")

    def test_skip_keeps_binding_and_merge_on_complete(self):
        cfg = tpms_core.default_config()
        cfg["profiles"]["lc150"]["sensors"] = {"55555555": "SP", "AAAAAAAA": "FR"}
        eng = tpms_core.TpmsEngine(config_data=cfg)
        eng.handle_command("PROFILE:WIZARD:START:lc150", now=1000.0)
        # Bond AAAAAAAA to FL (was FR), skip FR, RR, RL, SP
        eng.handle_command("WIZARD:CONFIRM:AAAAAAAA", now=1001.0)
        eng.handle_command("WIZARD:SKIP", now=1002.0)
        eng.handle_command("WIZARD:SKIP", now=1003.0)
        eng.handle_command("WIZARD:SKIP", now=1004.0)
        eng.handle_command("WIZARD:SKIP", now=1005.0)
        self.assertEqual(eng.app_state, "MONITOR")
        sensors = eng.config["profiles"]["lc150"]["sensors"]
        self.assertEqual(sensors.get("AAAAAAAA"), "FL")
        self.assertEqual(sensors.get("55555555"), "SP")

    def test_monitoring_continues_during_wizard(self):
        cfg = tpms_core.default_config()
        cfg["profiles"]["lc150"]["sensors"] = {"11111111": "FL"}
        eng = tpms_core.TpmsEngine(config_data=cfg)
        eng.handle_command("PROFILE:WIZARD:START:lc150", now=1000.0)
        self._send(eng, "11111111", 34.5, now=1005.0)
        self.assertAlmostEqual(eng.tires["FL"]["psi"], 34.5)

    def test_idle_timeout_and_target_deleted(self):
        eng = tpms_core.TpmsEngine()
        eng.handle_command("PROFILE:WIZARD:START:lc150", now=1000.0)
        self.assertTrue(eng.tick(1000.0 + tuning.WIZARD_IDLE_TIMEOUT_S))
        self.assertEqual(eng.app_state, "MONITOR")

        eng.handle_command('PROFILE:CREATE:{"name":"Extra","layout":"4W","target_psi":33}', now=2000.0)
        eng.handle_command("PROFILE:WIZARD:START:extra", now=2001.0)
        self.assertEqual(eng.app_state, "WIZARD")
        eng.handle_command("PROFILE:DELETE:extra", now=2002.0)
        self.assertEqual(eng.app_state, "MONITOR")


if __name__ == "__main__":
    unittest.main()
