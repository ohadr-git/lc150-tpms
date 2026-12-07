# Stage 5 tests

## Automated gate

From the repository root:

```bash
python3 tests/run_stage.py --stage 5
```

Expected result: exit code 0, `Stage 5: PASS`, and all Node tests passing.

Evidence: `stage/evidence/stage-5-results.json`.

## Coverage

- All earlier baseline and contract tests.
- Command encoding, response validation, fragmentation, coalescing, oversize and UTF-8.
- Listener-before-subscribe and daemon `hello` negotiation.
- Offline commands, disconnect, reconnect without a new device chooser, and no-permitted-device behavior.
- Malformed notifications and protocol errors.
- Node tests run with `--test-timeout` (`NODE_TEST_TIMEOUT_MS` in `tests/run_stage.py`), so a test that never settles fails the gate instead of stalling it.
- Bench round 2: a truncated first notification line is skipped and `connect()` still reaches `READY` with the `hello` result; a bad line between good ones does not block later responses; a bad line split across chunks, an oversize line, and bad lines followed by good ones in one chunk.
- Ack timeout with unknown outcome and late-response handling.
- Write failure recovery, queue limits and rejection of queued work on disconnect.
- Store update/notification behavior.

## Isolation

Node tests use fake BLE devices and fake timers. They do not access Bluetooth, the network or a browser.

## Failure handling

Stop. Report the command, exit code and test output. Do not apply Stage 6A.
