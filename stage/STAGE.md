# Stage 3A — BLE transport and protocol

## Changes

- Added `daemon/tpms_protocol.py`: versioned envelopes, newline framing, command validation, legacy test translation, and an idempotency cache.
- Added `daemon/tpms_transport.py`: one serialized notification writer, created once in `main()`. Telemetry coalesces to the newest snapshot; responses remain ordered. Messages are delivered whole: nothing is sent while unsubscribed, and a message is abandoned if its subscription session ends.
- Added `daemon/tpms_tuning.py` for chunk size, chunk delay and response queue limit.
- The command framer skips an oversize line and keeps the other commands in the same write.
- `main()` calls `dbus.mainloop.glib.threads_init()` before starting threads.
- BLE writes now require protocol v1 envelopes. The old web UI is not a supported client for this stage.
- Command execution uses snapshots and rolls back on `SAVE_FAILED`.
- Successful responses are idempotent by command ID for five minutes; ID reuse with a different payload returns `ID_CONFLICT`.
- Profile create/delete, threshold updates, rotation and manual bind validate the resulting config before mutation.
- `StartNotify` no longer starts an unbounded thread per subscription.

## Gate

Run `python3 tests/run_stage.py --stage 3A`. Real BLE pairing and encrypted transport are tested in Stage 3B.
