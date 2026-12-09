# LC150 TPMS staged WIP build

This repository is being rebuilt in gated stages. The result is a work-in-progress infrastructure baseline for later RTL-SDR/radio integration. It is not a final release and is not a real TPMS until a real receiver is implemented and verified.

## Fixed decisions

- Baseline: `11dbbe25cbf936dbfd41c3a1ee242274584352a3` (`main`, tree identical to `4d4668d`).
- Author for staged commits and package metadata: `Ohad Rubinstein`, email as recorded in `tests/baseline_info.json`.
- Export directory: `~/Documents/LC150-TPMS-Staged-Export/`.
- One cumulative source snapshot, test suite, manifest, patch and instruction set per stage.
- Stage N must pass all tests from Stages 0-N before Stage N+1 starts.
- The other Kiro publishes the tested WIP to `main` for the live environment test. `main` is a live-test target, not a final release.
- GitHub Pages deploys the WIP from `main`; the Pi pulls the exact tested commit.
- No SDR/RF decoder is invented. `live` remains reserved until a real receiver exists.
- No final release name, tag or production release claim is created.

## Stage map

| Stage | Scope | Gate |
|---|---|---|
| 0 | Immutable baseline, test harness, version manifest | Offline tests and fresh-zip extraction |
| 1 | Deployment exposure and migration | Static tests, Pi install/upgrade, Pages-to-BLE phone test |
| 2 | Versioned config and safe persistence | Unit tests plus Pi filesystem/config tests |
| 3A | BLE protocol and serialized transport | Fake-transport tests, daemon bench tests |
| 3B | BlueZ pairing, encryption and bond lifecycle | Target-Pi and phone security tests |
| 4 | Monitoring states and receiver boundary | Deterministic replay and state tests |
| 5 | Web BLE client | Node adapter tests plus phone connection tests |
| 6A | Web UI correctness | State/form tests plus phone UI checklist |
| 6B | PWA and 5-second Git updater | Update state tests plus staging/phone update tests |
| 7A | WIP CI and test deployment | Workflow, artifact and staging checks |
| 7B | Non-root service and config migration | Pi permissions, install, upgrade and rollback |
| 7C | WIP integration and handoff | Full live test on `main`, Pi and phone |

## Stage 0 contract

- Preserve the upstream application behavior.
- Separate `tests/baseline/` characterization tests from durable `tests/contract/` tests.
- `tests/stages.json` is the single registry of stage tests and required tools.
- Minimal D-Bus/GLib import fakes; no `/boot`, Bluetooth, network or real service access.
- Inline JavaScript checks are syntax-only.
- `web/version.json` holds the display version and monotonic build.
- Test evidence is generated, not handwritten.
- Every zip is extracted and tested before delivery.

## Stage 1 contract

- Stop/disable the legacy LAN web service and remove generated TLS material from the web root.
- Generate units for the actual install path and user.
- Default to daemon-only. Loopback diagnostic web requires an explicit flag.
- Bind only `127.0.0.1`; no wildcard listener.
- Web service runs unprivileged. Daemon privilege migration is Stage 7B.
- Pages-hosted PWA is the phone UI and must connect to Pi BLE with the Pi web service disabled.
- Stage 1 Pi tests are bench-only until Stage 3B.

## Stage 2 contract

- Versioned config with explicit missing, legacy, malformed, invalid and future-schema outcomes.
- Defaults only for documented optional fields, never structural vehicle or sensor data.
- Strict validation and sensor-ID case normalization with collision detection.
- No writes during reads. Preserve damaged files and one previous valid generation.
- `ConfigStore` has injected path, mount controller and clock.
- Serialized atomic writes report success/failure to the caller.
- Runtime config target for Stage 7B is `/var/lib/lc150-tpms/`.

## Stage 3A contract

- Versioned envelopes, command IDs, idempotency, stable errors and config revisions.
- One bounded outbound writer; responses are never dropped behind telemetry.
- Explicit client subscription semantics.
- Daemon-only bench stage unless a tested compatibility mode is added.

## Stage 3B contract

- Verify BlueZ behavior on the target Pi before implementation.
- Local privileged, bounded pairing window; no fixed passkey, MAC allowlist or custom secret.
- Document encryption/authentication limits honestly.
- Test fresh pairing, expiry, denial, persistence, revocation, reconnect and two-client behavior.
- No bonds, keys, MAC-specific fixtures or pairing captures in exports.

## Stage 4 contract

- `none` is the default receiver. `simulated` and `replay` are explicit. `live` is reserved.
- Payload carries source, receiver health, alert reasons and primary severity.
- Only documented threshold behavior is implemented.
- Monotonic freshness, validated stale timeout, deterministic replay and receiver-fault handling.

## Stage 5 contract

- Injectable Web Bluetooth adapter with an explicit connection state machine.
- Automatic reconnect only for previously permitted devices; otherwise require a tap.
- Streaming UTF-8 decode, bounded framing, serial command queue and acknowledgements.
- Unknown command outcomes reconcile via config revision before retry.
- Offline commands fail visibly; no persisted mutation queue.

## Stage 6A contract

- Separate server state from local form drafts and render tire updates in place.
- Explicit no-data, simulated, replay, stale, receiver-fault and alert presentations.
- Acknowledged profile, rotation and threshold operations with server errors.
- Layout-aware rotations and controls.

## Stage 6B contract

- Header displays the version of the running code (`web/app-version.js`, generated from `version.json`) and its WIP/build marker.
- "Git" is the published GitHub Pages app: the probe reads its `version.json`.
- Git probe sequence has a hard 5-second deadline and never blocks UI/BLE.
- Two identical valid probes are required; offline, timeout or disagreement keeps the existing app.
- Update decisions use `version` and monotonic `build`, not a self-referential commit.
- Service worker generation is deterministic and changes when assets change.
- Pages and modules come from one service-worker cache generation; a new worker takes over only on `SKIP_WAITING`.
- Never reload during BLE activity or a pending mutation; defer activation.
- Test the update path on the phone at Stage 7A with WIP deploys from `wip/staged-r3`, where CI stamps rising build numbers.

## Stage 7A contract

- WIP CI runs tests and builds a staging PWA.
- Test deployments get generated monotonic build identifiers.
- Scan artifacts for secrets and incorrect metadata.

## Stage 7B contract

- Dedicated service identity and verified least-privilege BlueZ D-Bus access.
- Import legacy boot config to `/var/lib/lc150-tpms/` without overwriting it.
- Backup, upgrade, reboot and rollback tests on the bench Pi.
- Stop if the permission model cannot be verified; never silently ship root as fixed.

## Stage 7C contract

- Test the exact WIP commit/artifact on `main`, Pages, Pi and phone.
- Produce `SDR_INTEGRATION_HANDOFF.md` and `MAIN_LIVE_TEST.md`.
- Publish `lc150-tpms-wip-handoff.zip` in the export directory.
- No SDR work starts until this live test passes.
