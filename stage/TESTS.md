# Stage 3B tests

## Automated gate

From the repository root:

```bash
python3 tests/run_stage.py --stage 3B
```

Expected result: exit code 0 and `Stage 3B: PASS`.

Evidence: `stage/evidence/stage-3B-results.json`.

## Coverage

- All earlier baseline and contract tests.
- Pairing-window duration, timeout and close behavior.
- Discoverable advertising during the window: properties BlueZ reads at each registration, re-registration on open and early close, none after expiry, state recorded before first registration, and recovery from a failed unregister.
- Paired+bonded authorization and unknown-peer rejection.
- Agent rejection outside the pairing window.
- Local control-socket permissions, commands and errors.
- Encryption flags on RX/TX characteristics.
- BLE writes rejected when security is uninitialized.

## Isolation

No real Bluetooth adapter, bond store or network is used. BlueZ is represented by injected fakes. Hardware behavior is covered separately.

## Failure handling

Stop. Report the command, exit code and test output. Do not apply Stage 4.
