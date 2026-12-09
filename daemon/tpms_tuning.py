"""Tuning values for the BLE notification path.

Each value states what reads it and what changes if it moves. Protocol limits
are derived from their specification values rather than written as bare numbers.
"""

# Bluetooth Core: the minimum (default) ATT_MTU on an LE link is 23 bytes.
ATT_DEFAULT_MTU = 23

# A Handle Value Notification PDU carries a 1-byte opcode and a 2-byte handle,
# so its value field is ATT_MTU - 3. BlueZ silently truncates a longer value
# (bt_gatt_server_send_notification in src/shared/gatt-server.c).
ATT_NOTIFICATION_OVERHEAD = 3

# Chunk size used by NotificationSender. The minimum MTU gives a size that is
# delivered whole on every LE link, whatever MTU each subscribed phone agreed.
# Raising it truncates chunks for any phone whose MTU is smaller.
NOTIFICATION_CHUNK_BYTES = ATT_DEFAULT_MTU - ATT_NOTIFICATION_OVERHEAD

# Pause between notification chunks, in seconds. BlueZ queues notifications
# without dropping them, so this paces sending rather than protecting delivery.
# Lower values finish a frame sooner and put more PDUs in BlueZ's queue at once.
NOTIFICATION_CHUNK_DELAY_SEC = 0.012

# Maximum command responses waiting to be sent. Further responses are refused
# with TransportBusy instead of growing memory.
NOTIFICATION_MAX_RESPONSES = 64

# Period of the telemetry broadcast in telemetry_loop(), in seconds. It bounds
# how late a stale or no-data transition reaches a phone. Lower values send more
# notifications for the same state.
TELEMETRY_INTERVAL_SEC = 2.0
