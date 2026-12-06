# Stage 0 tests

## Automated gate

From the repository root:

```bash
python3 tests/run_stage.py --stage 0
```

Expected result: exit code 0 and `Stage 0: PASS`.

Evidence is written to:

```text
stage/evidence/stage-0-results.json
```

## Coverage

- Upstream daemon import with minimal D-Bus/GLib fakes.
- Default profiles, sensor mapping, profile selection, simulated mode toggle and wizard cancellation.
- Default and example config consistency.
- Version manifest and author metadata.
- Inline JavaScript syntax.
- No private-key material in the package.

## Isolation

The gate does not use the network, Bluetooth, `/boot`, systemd or real D-Bus services. It writes only its evidence file and temporary JavaScript syntax-check files.

## Failure handling

Stop. Report the command, exit code and test output. Do not apply Stage 1.
