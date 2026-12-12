# LC150 TPMS protocol v2

Transport: newline-delimited UTF-8 JSON over the Nordic UART characteristics. One JSON object per line.

Every message in both directions carries `"v": 2`. A client rejects any message with another version (`UNSUPPORTED_VERSION`), and the daemon rejects any command with another version.

## Limits

| Limit | Value | Where it is enforced |
|---|---|---|
| Command line, phone to daemon | 4096 bytes | The daemon skips a longer line and answers `MESSAGE_TOO_LARGE`; the client refuses to send one. |
| One characteristic write, phone to daemon | 512 bytes | Web Bluetooth refuses a longer write. The client sends a longer command line as several writes (`MAX_WRITE_BYTES` and `splitCommandWrites` in `web/protocol.js`); the daemon reassembles them into one line. |
| Message line, daemon to phone | 8192 bytes | The client skips a longer line; the daemon refuses to send one and logs it. |
| Error text in a response or `wizard_error` | 120 characters | Longer text is cut. |
| Profiles in a config | 12 | Config validation. |
| Profile name | 24 characters (Unicode code points) | Config validation. |
| Pressure value (threshold or reading) | 0 to 50 psi | Config validation and the profile form for thresholds; receiver and replay validation for readings. A reading outside the range is ignored as invalid. |

The constants are `PROTOCOL_VERSION`, `MAX_COMMAND_BYTES` and `MAX_NOTIFICATION_BYTES` in both `daemon/tpms_protocol.py` and `web/protocol.js`, `MAX_ERROR_MESSAGE_CHARS` in `daemon/tpms_protocol.py`, and `MAX_PROFILES` and `MAX_PROFILE_NAME_CHARS` in `daemon/tpms_config.py`. `tests/contract/test_stage5_contract.py` checks that both sides agree, builds the largest config the caps allow, and checks that every message kind fits and that the longest reply wait fits the client's timeouts.

## Commands

```json
{"v":2,"id":"client-generated-id","command":"profile.select","payload":{"id":"prado_150"}}
```

- `v`: protocol version, currently 2.
- `id`: 1-64 characters from `A-Z`, `a-z`, digits, `_`, `.`, `:`, `-`.
- `command`: lowercase command name.
- `payload`: object. Command-specific fields are documented below.

## Responses

Success:

```json
{"v":2,"id":"client-generated-id","ok":true,"result":{},"config_revision":3,"config_status":"ok"}
```

Failure:

```json
{"v":2,"id":"client-generated-id","ok":false,"error":{"code":"SAVE_FAILED","message":"..."},"config_revision":2,"config_status":"save_failed"}
```

An invalid frame or unknown command ID may have a null `id`.

## Idempotency

A successful response to a state-changing command is cached for five minutes, keyed by the connection it arrived on and its command ID. Repeating the same ID and payload on that connection returns the cached response without re-executing. Reusing an ID with a different payload on that connection returns `ID_CONFLICT`. Another phone using the same ID is unaffected. Failed validation or persistence is not cached and may be retried with the same ID.

Read-only commands (`READ_ONLY_COMMANDS` in `daemon/tpms_protocol.py`: `ping`, `hello`, `profile.list`, `profile.get`) are never cached; each one runs and returns current data.

The web client starts command IDs with a random prefix chosen per page load, so a reloaded page or a second phone does not repeat IDs the daemon still remembers.

## Commands and payloads

| Command | Payload | Effect |
|---|---|---|
| `ping` | `{}` | Returns `pong`. |
| `hello` | `{}` | Returns `protocol`, the receiver `source` and `telemetry_interval_ms`, the telemetry period. The client treats telemetry as stale after `STALE_AFTER_INTERVALS` (`web/ble-client.js`) missed periods and reconnects. |
| `profile.list` | `{}` | Returns `profiles` (each `id`, `name`, `layout`) and `active_profile`. |
| `profile.get` | `{"id":"..."}` | Returns `profile`: `id`, `name`, `layout`, `asset`, `wheels`, `sensors` and the thresholds this version knows. |
| `profile.select` | `{"id":"prado_150"}` | Activates a profile and resets mode to highway. |
| `profile.create` | full profile object including `id` | Creates a profile; existing IDs are rejected. |
| `profile.delete` | `{"id":"..."}` | Deletes a profile except the last one. |
| `profile.thresholds` | `{"id":"...","thresholds":{...}}` | Updates and validates thresholds. |
| `profile.rotate` | `{"id":"...","swap_map":{"FL":"RL"}}` | Remaps sensors and validates the resulting layout. |
| `profile.bind` | `{"id":"...","wheel":"FL","sensor_id":"04D3C1"}` | Binds a sensor ID to a wheel. |
| `profile.wizard_start` | `{"id":"..."}` | Starts the pairing wizard for a profile. Returns the learn policy name and a random `session` token. |
| `wizard.cancel` | `{}` | Cancels the whole wizard without saving. |
| `wizard.request_detect` | `{}` | Asks the receiver for a candidate detect frame. Only the simulated receiver supports it; others return `NOT_SUPPORTED`. |
| `wizard.confirm` | `{"step": n, "session": "..."}` | Binds the candidate to the current wheel and advances. Fails with `STALE_SESSION` for an old wizard, `NO_CANDIDATE` if none is shown, or `STALE_STEP` if the wheel already changed. |
| `wizard.skip` | `{"step": n, "session": "..."}` | Advances without changing the current wheel's saved sensor. Also rejects an old session or step. |
| `mode.toggle` | `{}` | Toggles highway/off-road when allowed. |

The wizard offers a candidate sensor for each wheel in the profile's preset order. `wizard.confirm` binds it; `wizard.skip` leaves the wheel's saved sensor unchanged. Nothing is saved until the last wheel. The daemon then merges the new bindings into the profile's existing sensor map, so skipped wheels are preserved. If every wheel is skipped, the config is not written. A failed save is reported as `wizard_error` (`SAVE_FAILED`) and the wizard stays on the last step for retry. Starting or cancelling a wizard clears `wizard_error`. `wizard_error_seq` increases on every start, cancel and result, so a client shows an error once, when the number changes, even if the same error repeats.

Off-road mode applies only while the active profile has `offroad_enabled`. After any successful save that leaves the active profile without off-road, including creating a profile and deleting the active one, the mode returns to highway.

`offroad_enter_psi`, `offroad_exit_psi` and `trail_max_delta` are reserved: they are validated and stored for compatibility but are not used for mode transitions or alerts in this version.

## Telemetry

The daemon sends telemetry every `TELEMETRY_INTERVAL_SEC` (`daemon/tpms_tuning.py`) while a phone is subscribed, and after every command. It has no `ok` field, which is how a client tells it from a response. `state` is `MONITOR` or `WIZARD`.

Both states carry `v`, `state`, `config_status`, `config_save_status`, `config_revision`, `source`, `receiver_status`, `wizard_error` (null when none) and `wizard_error_seq`.

`config_status` is the result of loading the config at start (`ok`, `legacy`, `missing`, `corrupt`, `invalid`, `unsupported_schema` or `io_error`); a failed save never overwrites it. `config_save_status` is the result of the last save (`ok` or `save_failed`).

`MONITOR` also carries `simulated`, `mode`, `active_profile`, and the active profile's `name`, `asset`, `layout`, `wheels` and `thresholds`, plus `tires`. Telemetry does not list the other profiles: read them with `profile.list` and `profile.get`, and read them again when `config_revision` changes.

`WIZARD` also carries `wizard_profile_id`, `wizard_profile_name`, `wizard_policy`, `wizard_session`, `wizard_candidate`, `wizard_candidate_protocol`, `wizard_candidate_rssi`, `wizard_candidate_sightings`, `wizard_candidate_last_seen_sec`, `wizard_saved_sensor`, `detect_supported`, `step`, `step_num`, `total_steps`, `asset` and `layout`. The session token must be echoed by `wizard.confirm` and `wizard.skip`; a command from an older wizard is rejected.

Monitoring fields:

- `source`: `none`, `simulated`, `replay` or `live`. Live input comes from one supervised `rtl_433` child and requires the radio config section.
- `simulated`: true only for simulated data.
- `receiver_status`: receiver health such as `not_configured`, `starting`, `running`, `degraded`, `stopped` or `fault`.
- `tires.<wheel>.reasons`: all applicable reasons.
- `tires.<wheel>.primary`: the highest-priority reason.
- `tires.<wheel>.last_seen_sec`: seconds since the reading arrived, or null.
- `tires.<wheel>.rssi`: a number, or null when the reading had none.
- `tires.<wheel>.battery`: `"OK"` or `"LOW"` (`BATTERY_STATES` in `daemon/tpms_state.py`), or null when the reading had none or reported another value.

Reason codes are `OK`, `CHECK_PRESSURE`, `HIGH_TEMPERATURE`, `LOW_PRESSURE`, `UNPAIRED`, `STALE`, `NO_DATA` and `RECEIVER_FAULT`. Simulated and replayed values must be labeled as such by the client.

## Persistence

Mutating commands are applied to a snapshot. If the config save fails, the snapshot is restored and the response is `SAVE_FAILED`. The daemon does not report a successful config revision for a failed save. Runtime state (mode, readings, wizard and monitor/wizard state) changes only after the save succeeds, so a failed save leaves it as it was.

The response to a command is queued before the telemetry that follows it.

## Notifications

Telemetry and responses are separate messages. Telemetry is coalesced to the newest snapshot; responses are queued in order and are sent before queued telemetry. A response queue overflow returns `BUSY` at the enqueue boundary. A response can still wait behind one telemetry message that is already being written.

Each message is written as notification chunks of `NOTIFICATION_CHUNK_BYTES` (`daemon/tpms_tuning.py`), the value size that fits the minimum ATT MTU, so no phone's link truncates a chunk. A message is delivered whole or not at all:

- Nothing is queued or written while no phone is subscribed.
- A subscription session starts when the first phone subscribes. Queued items from an earlier session are dropped.
- A message whose session ends while it is being written is abandoned at the next chunk.

BlueZ starts forwarding notifications to a newly subscribed phone before the daemon's `StartNotify` runs. A second phone that subscribes while messages are flowing can therefore receive the tail of one message as its first line. Clients must skip a line that fails to parse and continue with the next one.

## Command framing

Commands are newline-delimited, and one command line may arrive over several writes. A command line longer than the size limit is skipped up to its newline and answered with `MESSAGE_TOO_LARGE`; other commands in the same write are still processed. A line that cannot be decoded or encoded, including numbers outside the finite range (for example `1e400`) and unpaired surrogates, gets an error response with its own ID where it has one, and later lines in the same write still run.

If a write after the first piece of a command fails, the client reports `WRITE_FAILED` with outcome `unknown`, because the daemon may already hold part of the line.

## Compatibility

Version 2 replaces version 1: monitor telemetry no longer carries `profiles`, `profile.list` and `profile.get` were added, and telemetry carries `v`. A version 1 client rejects every version 2 message as `UNSUPPORTED_VERSION` rather than misreading it.

The Python `handle_incoming_command()` function remains for the Stage 0-3B characterization tests. From Stage 4 the old `SIM:*` commands are not accepted. BLE writes use the versioned protocol above. The old web UI is not a supported client from Stage 3A.
