# LC150 TPMS protocol v1

Transport: newline-delimited UTF-8 JSON over the Nordic UART characteristics. One JSON object per line. The maximum command line is 4096 bytes.

## Commands

```json
{"v":1,"id":"client-generated-id","command":"profile.select","payload":{"id":"prado_150"}}
```

- `v`: protocol version, currently 1.
- `id`: 1-64 characters from `A-Z`, `a-z`, digits, `_`, `.`, `:`, `-`.
- `command`: lowercase command name.
- `payload`: object. Command-specific fields are documented below.

## Responses

Success:

```json
{"v":1,"id":"client-generated-id","ok":true,"result":{},"config_revision":3,"config_status":"ok"}
```

Failure:

```json
{"v":1,"id":"client-generated-id","ok":false,"error":{"code":"SAVE_FAILED","message":"..."},"config_revision":2,"config_status":"save_failed"}
```

An invalid frame or unknown command ID may have a null `id`.

## Idempotency

A successful response is cached by command ID for five minutes. Repeating the same ID and payload returns the cached response without re-executing. Reusing an ID with a different payload returns `ID_CONFLICT`. Failed validation or persistence is not cached and may be retried with the same ID.

## Commands and payloads

| Command | Payload | Effect |
|---|---|---|
| `ping` | `{}` | Returns `pong`. |
| `hello` | `{}` | Returns the protocol version and receiver source. |
| `profile.select` | `{"id":"prado_150"}` | Activates a profile and resets mode to highway. |
| `profile.create` | full profile object including `id` | Creates a profile; existing IDs are rejected. |
| `profile.delete` | `{"id":"..."}` | Deletes a profile except the last one. |
| `profile.thresholds` | `{"id":"...","thresholds":{...}}` | Updates and validates thresholds. |
| `profile.rotate` | `{"id":"...","swap_map":{"FL":"RL"}}` | Remaps sensors and validates the resulting layout. |
| `profile.bind` | `{"id":"...","wheel":"FL","sensor_id":"04D3C1"}` | Binds a sensor ID to a wheel. |
| `profile.wizard_start` | `{"id":"..."}` | Starts the pairing wizard for a profile. Returns the learn policy name. |
| `wizard.cancel` | `{}` | Cancels the wizard and returns to monitor state. |
| `wizard.request_detect` | `{}` | Asks the receiver for a detect frame. Only the simulated receiver supports it; others return `NOT_SUPPORTED`. |

The wizard binds sensors from receiver readings, one wheel at a time, using a pluggable learn policy. `wizard.request_detect` does not bind anything itself; progress arrives in telemetry. When the last wheel is bound the result is validated and saved; a failure is reported as `wizard_error` in the next monitor payload (`INVALID_RESULT: ...` or `SAVE_FAILED`).

Wizard payloads include `wizard_policy` and `detect_supported`. Monitor payloads include `wizard_error` (null when none).
| `mode.toggle` | `{}` | Toggles highway/off-road when allowed. |

## Persistence

Mutating commands are applied to a snapshot. If the config save fails, the snapshot is restored and the response is `SAVE_FAILED`. The daemon does not report a successful config revision for a failed save.

## Notifications

Telemetry and responses are separate messages. Telemetry is coalesced to the newest snapshot; responses are queued in order. A response queue overflow returns `BUSY` at the enqueue boundary.

Each message is written as notification chunks of `NOTIFICATION_CHUNK_BYTES` (`daemon/tpms_tuning.py`), the value size that fits the minimum ATT MTU, so no phone's link truncates a chunk. A message is delivered whole or not at all:

- Nothing is queued or written while no phone is subscribed.
- A subscription session starts when the first phone subscribes. Queued items from an earlier session are dropped.
- A message whose session ends while it is being written is abandoned at the next chunk.

BlueZ starts forwarding notifications to a newly subscribed phone before the daemon's `StartNotify` runs. A second phone that subscribes while messages are flowing can therefore receive the tail of one message as its first line. Clients must skip a line that fails to parse and continue with the next one.

## Command framing

Commands are newline-delimited. A command line longer than the size limit is skipped up to its newline and answered with `MESSAGE_TOO_LARGE`; other commands in the same write are still processed.

## Compatibility

The Python `handle_incoming_command()` function remains for the Stage 0-3B characterization tests. From Stage 4 the old `SIM:*` commands are not accepted. BLE writes use the versioned protocol above. The old web UI is not a supported client from Stage 3A.
## Stage 4 monitoring fields

Monitor payloads include:

- `source`: `none`, `simulated` or `replay`. `live` is reserved.
- `simulated`: true only for simulated data.
- `receiver_status`: receiver health such as `not_configured`, `running`, `finished` or `fault`.
- `tires.<wheel>.reasons`: all applicable reasons.
- `tires.<wheel>.primary`: the highest-priority reason.
- `tires.<wheel>.last_seen_sec`: seconds since the reading arrived, or null.

Reason codes are `OK`, `CHECK_PRESSURE`, `HIGH_TEMPERATURE`, `LOW_PRESSURE`, `UNPAIRED`, `STALE`, `NO_DATA` and `RECEIVER_FAULT`. Simulated and replayed values must be labeled as such by the client.
