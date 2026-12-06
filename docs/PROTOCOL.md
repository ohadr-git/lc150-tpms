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
| `profile.select` | `{"id":"prado_150"}` | Activates a profile and resets mode to highway. |
| `profile.create` | full profile object including `id` | Creates a profile; existing IDs are rejected. |
| `profile.delete` | `{"id":"..."}` | Deletes a profile except the last one. |
| `profile.thresholds` | `{"id":"...","thresholds":{...}}` | Updates and validates thresholds. |
| `profile.rotate` | `{"id":"...","swap_map":{"FL":"RL"}}` | Remaps sensors and validates the resulting layout. |
| `profile.bind` | `{"id":"...","wheel":"FL","sensor_id":"04D3C1"}` | Binds a sensor ID to a wheel. |
| `profile.wizard_start` | `{"id":"..."}` | Starts the simulated pairing wizard. |
| `wizard.cancel` | `{}` | Returns to monitor state. |
| `wizard.simulate` | `{}` | Advances the simulated wizard. |
| `mode.toggle` | `{}` | Toggles highway/off-road when allowed. |

## Persistence

Mutating commands are applied to a snapshot. If the config save fails, the snapshot is restored and the response is `SAVE_FAILED`. The daemon does not report a successful config revision for a failed save.

## Notifications

Telemetry and responses are separate messages. Telemetry is coalesced to the newest snapshot; responses are queued in order. A response queue overflow returns `BUSY` at the enqueue boundary.

## Compatibility

The Python `handle_incoming_command()` function remains for baseline characterization tests. BLE writes use the versioned protocol above. The old web UI is not a supported Stage 3A client.
