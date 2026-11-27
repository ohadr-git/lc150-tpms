"""Runtime tuning constants for the LC150 TPMS daemon and core."""

# Read by tpms_ble_daemon.py heartbeat timer. Increase to reduce BLE traffic; decrease for faster link-loss detection.
HEARTBEAT_S = 5.0

# Read by tpms_ble_daemon.py Outbox. Increase only when ATT MTU negotiation provides a larger payload; decrease if notifications drop.
CHUNK_BYTES_DEFAULT = 20

# Read by tpms_core.py Outbox.update_mtu. Caps BLE notification chunk size below the GATT 512-byte limit for Raspberry Pi 3 stability; decrease if notifications drop.
CHUNK_BYTES_MAX = 20

# Read by tpms_ble_daemon.py Outbox. Increase if BlueZ drops notification chunks; decrease to speed up message delivery.
CHUNK_INTERVAL_MS = 12

# Read by tpms_ble_daemon.py rtl_433_worker. Increase to avoid tight restart loops on hardware failure; decrease for faster recovery.
RTL_RESTART_DELAY_S = 3.0

# Read by tpms_ble_daemon.py rtl_433_worker. Increase if rtl_433 fails slowly on startup; decrease to report healthy sooner.
SDR_STARTUP_GRACE_S = 5.0

# Read by tpms_core.py heard registry. Increase to collapse wider bursts of identical frames; decrease if rapid distinct readings are missed.
DUP_WINDOW_S = 1.0

# Read by tpms_core.py heard registry. Increase to retain quiet sensors longer; decrease to prune passing vehicles sooner.
HEARD_TTL_S = 600

# Read by tpms_core.py heard message builder. Increase to show more nearby sensors; decrease to keep BLE payloads smaller.
HEARD_MAX_SENT = 10

# Read by tpms_core.py heard throttling. Increase to reduce BLE traffic in busy RF areas; decrease for faster UI updates.
HEARD_MIN_INTERVAL_S = 2.0

# Read by tpms_core.py tire status evaluator (provisional, set from first live drive log). Increase if normal driving triggers false STALE; decrease to detect dead sensors sooner.
STALE_AFTER_S = 300

# Read by tpms_core.py PairingWizard. Increase to require more transmissions before qualifying; decrease if sensors send very short bursts.
WIZARD_MIN_FRAMES = 2

# Read by tpms_core.py PairingWizard. Increase to ignore minor pressure noise; decrease if sensors wake late during a bleed.
WIZARD_MIN_DROP_PSI = 0.5

# Read by tpms_core.py PairingWizard. Increase to be stricter about what counts as waking from silence; decrease if sensors report more frequently while parked.
WIZARD_QUIET_BEFORE_S = 120

# Read by tpms_core.py PairingWizard. Increase to keep candidate history longer across steps; decrease to forget older bleeds sooner.
WIZARD_CANDIDATE_LOOKBACK_S = 90

# Read by tpms_core.py PairingWizard. Increase to allow slower walk-around pairing; decrease to return to monitoring sooner when abandoned.
WIZARD_IDLE_TIMEOUT_S = 600

# Read by tpms_ble_daemon.py UartRxCharacteristic. Increase if valid commands exceed this length; decrease to bound memory on malformed input.
RX_BUFFER_MAX_BYTES = 4096

# Read by tests/test_protocol.py size guard. Increase only if protocol state payload intentionally grows; decrease to tighten BLE airtime budget.
STATE_MSG_MAX_BYTES = 1200
