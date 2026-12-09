"""Stage 2 versioned configuration and persistence tests."""

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from daemon.tpms_config import (
    SCHEMA_VERSION,
    BootMountController,
    ConfigError,
    ConfigStore,
    default_config,
)
from tests.daemon_loader import load_daemon


class RecordingMount:
    def __init__(self, fail=False):
        self.events = []
        self.fail = fail

    @contextmanager
    def writable(self):
        self.events.append("enter")
        if self.fail:
            raise OSError("simulated mount failure")
        try:
            yield
        finally:
            self.events.append("exit")


class Stage2ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage2-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)
        self.path = self.temp_dir / "tpms_config.json"
        self.mount = RecordingMount()
        self.clock = lambda: datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        self.store = ConfigStore(self.path, mount_controller=self.mount, clock=self.clock)

    def write_raw(self, text):
        self.path.write_text(text, encoding="utf-8")

    def write_config(self, config):
        self.path.write_text(json.dumps(config), encoding="utf-8")

    def test_missing_load_is_read_only(self):
        result = self.store.load()
        self.assertEqual(result.status, "missing")
        self.assertIn("profiles", result.config)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.mount.events, [])

    def test_ensure_initialized_writes_versioned_defaults(self):
        self.store.ensure_initialized()
        self.assertTrue(self.path.is_file())
        result = self.store.load()
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.config["schema_version"], SCHEMA_VERSION)
        self.assertEqual(self.mount.events, ["enter", "exit"])

    def test_legacy_load_normalizes_without_writing(self):
        legacy = default_config()
        del legacy["schema_version"]
        legacy["profiles"]["prado_150"]["sensors"] = {"04d3c1": "FL"}
        self.write_config(legacy)
        before = self.path.read_bytes()
        result = self.store.load()
        self.assertEqual(result.status, "legacy")
        self.assertEqual(result.config["schema_version"], SCHEMA_VERSION)
        self.assertIn("04D3C1", result.config["profiles"]["prado_150"]["sensors"])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.mount.events, [])

    def test_malformed_load_preserves_file_until_recovery(self):
        self.write_raw("{not json")
        result = self.store.load()
        self.assertEqual(result.status, "corrupt")
        self.assertTrue(self.path.exists())
        preserved = self.store.preserve_damaged(result.status)
        # The original stays in place so the next start reports the same fault
        # instead of seeing a missing file and writing the defaults.
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{not json")
        self.assertIn(".corrupt-20260102T030405Z-", preserved.name)
        self.assertEqual(preserved.read_text(encoding="utf-8"), "{not json")

    def test_invalid_structure_is_not_merged_into_validity(self):
        self.write_config({"schema_version": 1, "profiles": []})
        result = self.store.load()
        self.assertEqual(result.status, "invalid")
        self.assertIn("profiles", result.config)
        self.assertTrue(self.path.exists())
        preserved = self.store.preserve_damaged(result.status)
        self.assertIn(".invalid-", preserved.name)

    def test_future_schema_is_preserved_not_overwritten(self):
        self.write_config({"schema_version": 999, "profiles": {}})
        result = self.store.load()
        self.assertEqual(result.status, "unsupported_schema")
        self.assertTrue(self.path.exists())
        with self.assertRaises(ConfigError):
            self.store.save(default_config())
        self.assertTrue(self.path.exists())

    def test_duplicate_json_keys_are_rejected(self):
        self.write_raw('{"schema_version": 1, "schema_version": 1}')
        self.assertEqual(self.store.load().status, "corrupt")

    def test_non_finite_numbers_are_rejected(self):
        self.write_raw('{"schema_version": 1, "value": NaN}')
        self.assertEqual(self.store.load().status, "corrupt")

    def test_exponent_overflow_number_is_rejected(self):
        text = json.dumps(default_config())
        self.assertIn('"temp_warn_c": 75.0', text)
        self.write_raw(text.replace('"temp_warn_c": 75.0', '"temp_warn_c": 1e400', 1))
        self.assertIn(self.store.load().status, {"corrupt", "invalid"})

    def test_huge_integer_threshold_is_rejected(self):
        config = default_config()
        config["profiles"]["prado_150"]["thresholds"]["temp_warn_c"] = 10 ** 400
        self.write_config(config)
        result = self.store.load()
        self.assertEqual(result.status, "invalid")
        self.assertIn("temp_warn_c", result.message)

    def test_threshold_physical_bounds_are_enforced(self):
        cases = (
            ("target_psi", 50.1),
            ("target_psi", -0.1),
            ("offroad_target_psi", 50.1),
            ("temp_warn_c", 501.0),
            ("temp_warn_c", -101.0),
        )
        for key, value in cases:
            with self.subTest(key=key, value=value):
                config = default_config()
                config["profiles"]["prado_150"]["thresholds"][key] = value
                self.write_config(config)
                result = self.store.load()
                self.assertEqual(result.status, "invalid")
                self.assertIn(key, result.message)

    def test_lone_surrogate_is_rejected_not_crashed(self):
        config = default_config()
        config["profiles"]["prado_150"]["name"] = "\ud800"
        self.write_config(config)
        self.assertEqual(self.store.load().status, "corrupt")
        with self.assertRaises(ConfigError):
            self.store.save(config)

    def test_unserializable_unknown_field_raises_config_error(self):
        config = default_config()
        config["future_field"] = object()
        with self.assertRaises(ConfigError):
            self.store.save(config)

    def test_non_finite_float_save_raises_config_error(self):
        config = default_config()
        config["profiles"]["prado_150"]["thresholds"]["target_psi"] = float("inf")
        with self.assertRaises(ConfigError):
            self.store.save(config)

    def test_sensor_case_collision_is_rejected(self):
        config = default_config()
        config["profiles"]["prado_150"]["sensors"] = {"04d3c1": "FL", "04D3C1": "FR"}
        self.write_config(config)
        self.assertEqual(self.store.load().status, "invalid")

    def test_invalid_sensor_id_is_rejected(self):
        config = default_config()
        config["profiles"]["prado_150"]["sensors"] = {"XYZ": "FL"}
        self.write_config(config)
        self.assertEqual(self.store.load().status, "invalid")

    def test_sensor_wheel_must_exist_in_layout(self):
        config = default_config()
        config["profiles"]["prado_150"]["sensors"] = {"04D3C1": "FRONT"}
        self.write_config(config)
        self.assertEqual(self.store.load().status, "invalid")

    def test_threshold_relationships_are_enforced(self):
        config = default_config()
        config["profiles"]["prado_150"]["thresholds"]["highway_low_psi"] = 34.0
        self.write_config(config)
        self.assertEqual(self.store.load().status, "invalid")

    def test_save_round_trip_and_previous_generation(self):
        self.store.ensure_initialized()
        original = self.path.read_bytes()
        config = default_config()
        config["profiles"]["prado_150"]["thresholds"]["target_psi"] = 36.0
        result = self.store.save(config)
        self.assertTrue(result.previous_path)
        self.assertEqual(Path(result.previous_path).read_bytes(), original)
        loaded = self.store.load()
        self.assertEqual(loaded.status, "ok")
        self.assertEqual(loaded.config["profiles"]["prado_150"]["thresholds"]["target_psi"], 36.0)
        self.assertEqual(self.mount.events, ["enter", "exit", "enter", "exit"])

    def test_save_refuses_to_overwrite_invalid_existing(self):
        self.write_raw("{broken")
        with self.assertRaises(ConfigError):
            self.store.save(default_config())
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{broken")

    def test_save_leaves_no_temporary_files(self):
        self.store.save(default_config())
        self.assertEqual(list(self.temp_dir.glob("*.tmp")), [])

    def test_fallback_defaults_are_not_mutated(self):
        first = self.store.load().config
        first["profiles"].clear()
        second = self.store.load().config
        self.assertIn("prado_150", second["profiles"])

    def test_unknown_fields_survive_save_and_load(self):
        config = default_config()
        config["future_top_level"] = {"keep": True}
        config["profiles"]["prado_150"]["future_profile_field"] = "keep"
        config["profiles"]["prado_150"]["thresholds"]["future_threshold"] = 1.25
        self.store.save(config)
        loaded = self.store.load().config
        self.assertEqual(loaded["future_top_level"], {"keep": True})
        self.assertEqual(loaded["profiles"]["prado_150"]["future_profile_field"], "keep")
        self.assertEqual(loaded["profiles"]["prado_150"]["thresholds"]["future_threshold"], 1.25)

    def test_mount_failure_does_not_replace_existing_config(self):
        self.store.ensure_initialized()
        before = self.path.read_bytes()
        failing = ConfigStore(self.path, mount_controller=RecordingMount(fail=True), clock=self.clock)
        config = default_config()
        config["profiles"]["prado_150"]["thresholds"]["target_psi"] = 36.0
        with self.assertRaises(OSError):
            failing.save(config)
        self.assertEqual(self.path.read_bytes(), before)

    def test_example_config_is_valid_current_schema(self):
        example_path = Path(__file__).resolve().parents[2] / "config" / "tpms_config.example.json"
        example = json.loads(example_path.read_text(encoding="utf-8"))
        validated = self.store.save(example)
        self.assertTrue(Path(validated.path).is_file())
        self.assertEqual(self.store.load().status, "ok")

    def test_damaged_config_stays_faulty_across_restarts(self):
        self.write_raw("{not json")
        copies = []
        for _ in range(3):
            store = ConfigStore(self.path, mount_controller=RecordingMount(), clock=self.clock)
            result = store.load()
            self.assertEqual(result.status, "corrupt")
            copies.append(store.preserve_damaged(result.status))
            with self.assertRaises(ConfigError):
                store.save(default_config())
            self.assertEqual(self.path.read_text(encoding="utf-8"), "{not json")
        self.assertEqual(len(set(copies)), 1)
        self.assertEqual(len(list(self.temp_dir.glob("tpms_config.json.corrupt-*"))), 1)

    def test_future_schema_stays_in_place_after_preservation(self):
        self.write_config({"schema_version": 999, "profiles": {}})
        before = self.path.read_bytes()
        result = self.store.load()
        preserved = self.store.preserve_damaged(result.status)
        self.assertIn(".future-", preserved.name)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.load().status, "unsupported_schema")
        with self.assertRaises(ConfigError):
            self.store.save(default_config())
        self.assertEqual(self.path.read_bytes(), before)

    def test_changed_damaged_content_gets_its_own_copy(self):
        self.write_raw("{not json")
        first = self.store.preserve_damaged("corrupt")
        self.write_raw("{still not json")
        second = self.store.preserve_damaged("corrupt")
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_text(encoding="utf-8"), "{not json")
        self.assertEqual(second.read_text(encoding="utf-8"), "{still not json")


class FakeRun:
    def __init__(self, results=None):
        self.calls = []
        self.results = list(results or [])

    def __call__(self, command, **kwargs):
        self.calls.append(command)
        code, stderr = self.results.pop(0) if self.results else (0, "")
        return subprocess.CompletedProcess(command, code, stdout="", stderr=stderr)


def mounts_with(options, mount_point="/boot/firmware"):
    return lambda: (
        "/dev/mmcblk0p2 / ext4 rw,noatime 0 0\n"
        f"/dev/mmcblk0p1 {mount_point} vfat {options} 0 2\n"
    )


class BootMountControllerTests(unittest.TestCase):
    def test_read_only_partition_is_remounted_and_restored(self):
        run = FakeRun()
        controller = BootMountController("/boot/firmware", mounts_reader=mounts_with("ro,relatime"), runner=run)
        with controller.writable():
            pass
        self.assertEqual(
            run.calls,
            [
                ["mount", "-o", "remount,rw", "/boot/firmware"],
                ["mount", "-o", "remount,ro", "/boot/firmware"],
            ],
        )

    def test_writable_partition_is_left_writable(self):
        run = FakeRun()
        controller = BootMountController("/boot/firmware", mounts_reader=mounts_with("rw,relatime"), runner=run)
        with controller.writable():
            pass
        self.assertEqual(run.calls, [])

    def test_failed_read_write_remount_raises_before_writing(self):
        run = FakeRun([(32, "mount: permission denied")])
        controller = BootMountController("/boot/firmware", mounts_reader=mounts_with("ro"), runner=run)
        wrote = []
        with self.assertRaises(OSError) as raised:
            with controller.writable():
                wrote.append(True)
        self.assertEqual(wrote, [])
        self.assertIn("permission denied", str(raised.exception))
        self.assertEqual(run.calls, [["mount", "-o", "remount,rw", "/boot/firmware"]])

    def test_failed_read_only_restore_is_logged(self):
        run = FakeRun([(0, ""), (32, "mount: busy")])
        controller = BootMountController("/boot/firmware", mounts_reader=mounts_with("ro"), runner=run)
        with self.assertLogs(level="ERROR") as logs:
            with controller.writable():
                pass
        self.assertIn("mount: busy", "\n".join(logs.output))

    def test_escaped_mount_point_is_matched(self):
        run = FakeRun()
        controller = BootMountController(
            "/boot/my firmware",
            mounts_reader=mounts_with("ro", mount_point="/boot/my\\040firmware"),
            runner=run,
        )
        with controller.writable():
            pass
        self.assertEqual(len(run.calls), 2)


class Stage2DaemonConfigTests(unittest.TestCase):
    """The daemon's own startup path, run twice against one damaged file."""

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage2-daemon-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)
        self.path = self.temp_dir / "tpms_config.json"
        self.daemon = load_daemon()

    def start(self):
        # Use the daemon's own imports so its except clauses see the same
        # ConfigError class the store raises.
        config_module = sys.modules[self.daemon.ConfigStore.__module__]
        self.daemon.config_store = self.daemon.ConfigStore(
            self.path, mount_controller=config_module.NullMountController()
        )
        self.daemon.load_config()
        return self.daemon.config_status

    def test_missing_config_initialization_sets_ok(self):
        self.assertEqual(self.start(), "ok")
        self.assertTrue(self.path.is_file())
        self.assertEqual(self.daemon.config_save_status, "ok")

    def test_save_failure_keeps_load_status_and_telemetry_fields(self):
        self.path.write_text(json.dumps({"schema_version": 999, "profiles": {}}), encoding="utf-8")
        before = self.path.read_bytes()
        self.assertEqual(self.start(), "unsupported_schema")
        self.assertFalse(self.daemon.persist_config())
        self.assertEqual(self.daemon.config_status, "unsupported_schema")
        self.assertEqual(self.daemon.config_save_status, "save_failed")

        class Capture:
            # Stands in for a sender with one phone subscribed.
            subscribed = True

            def __init__(self):
                self.text = ""

            def send_notification(self, text):
                self.text = text

            def enqueue(self, data, telemetry):
                self.text = data.decode("utf-8")

        capture = Capture()
        self.daemon.tx_characteristic = capture
        if hasattr(self.daemon, "start_notification_sender"):
            self.daemon.notification_sender = capture
        self.daemon.broadcast_telemetry()
        payload = json.loads(capture.text)
        self.assertEqual(payload["config_status"], "unsupported_schema")
        self.assertEqual(payload["config_save_status"], "save_failed")
        self.assertEqual(self.path.read_bytes(), before)

    def test_io_error_is_logged_at_error(self):
        self.daemon.config_store = self.daemon.ConfigStore(self.temp_dir)
        with self.assertLogs(level="ERROR") as logs:
            self.daemon.load_config()
        self.assertEqual(self.daemon.config_status, "io_error")
        self.assertIn("Config io_error", "\n".join(logs.output))

    def test_corrupt_config_is_not_replaced_by_defaults_on_restart(self):
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.start(), "corrupt")
        self.assertEqual(self.start(), "corrupt")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{not json")

    def test_save_during_fault_does_not_replace_the_damaged_file(self):
        self.path.write_text(json.dumps({"schema_version": 999, "profiles": {}}), encoding="utf-8")
        before = self.path.read_bytes()
        self.assertEqual(self.start(), "unsupported_schema")
        self.assertFalse(self.daemon.persist_config())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.start(), "unsupported_schema")


if __name__ == "__main__":
    unittest.main()
