"""Load the daemon with offline D-Bus/GLib fakes."""

import importlib.util
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
FAKES = TESTS / "fakes"
DAEMON = REPO / "daemon" / "tpms_ble_daemon.py"


def load_daemon():
    fake_path = str(FAKES)
    if fake_path not in sys.path:
        sys.path.insert(0, fake_path)
    spec = importlib.util.spec_from_file_location("tpms_ble_daemon_under_test", DAEMON)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {DAEMON}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
