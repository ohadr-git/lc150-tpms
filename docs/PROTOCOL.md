# LC150 TPMS — Protocol v2 Specification

Every message sent from the Raspberry Pi BLE daemon (`UART_TX`) is a single UTF-8 JSON object with compact separators terminated by `\n`, containing `"t"` (message type) and `"proto": 2`.

`PROTO = 2` is defined in `daemon/tpms_core.py` and `APP_PROTO = 2` is defined in `web/version.js`.

## Daemon -> App Messages (`UART_TX`)

### `config`
Sent on BLE notification subscribe (`StartNotify`), on `PING`, and on any configuration change.
```json
{
  "t": "config",
  "proto": 2,
  "build": "<daemon git short sha or 'unknown'>",
  "config_error": null,
  "layouts": {},
  "active_profile": "lc150",
  "profiles": [
    {
      "id": "lc150",
      "name": "Land Cruiser 150",
      "layout": "5W",
      "asset": "lc150_2015",
      "wheels": ["FL", "FR", "RR", "RL", "SP"],
      "sensors": {"FB0A43E7": "FL"},
      "thresholds": {}
    }
  ]
}
```

### `state`
Sent on the periodic heartbeat (`HEARTBEAT_S`) and on every tire, mode, SDR health, or wizard state change. `seq` increments by 1 on every `state` message.
```json
{
  "t": "state",
  "proto": 2,
  "seq": 123,
  "app_state": "MONITOR",
  "active_profile": "lc150",
  "mode": "HIGHWAY",
  "mode_source": "AUTO",
  "sdr": {"healthy": true, "last_output_sec": 4, "last_error": null},
  "tires": {
    "FL": {
      "psi": 34.25,
      "temp": 21.0,
      "sensor_id": "F0D5AEE3",
      "rssi": -55.2,
      "battery": "UNKNOWN",
      "sensor_status": 128,
      "last_seen_sec": 12,
      "status": "OK",
      "reasons": []
    }
  }
}
```

### `wizard`
Sent while `app_state == "WIZARD"` on start and on every wizard update. Carries no `sdr` field (read SDR health from `state`).
```json
{
  "t": "wizard",
  "proto": 2,
  "profile_id": "lc150",
  "profile_name": "Land Cruiser 150",
  "asset": "lc150_2015",
  "layout": "5W",
  "step_wheel": "FR",
  "step_num": 2,
  "total_steps": 5,
  "idle_timeout_sec": 540,
  "bonded": {"F0D5AEE3": "FL"},
  "candidates": [
    {
      "sensor_id": "FB0A43E7",
      "frames": 4,
      "first_psi": 34.0,
      "min_psi": 32.5,
      "last_psi": 32.5,
      "drop_psi": 1.5,
      "rssi": -48.0,
      "age_sec": 3,
      "woke_from_silence": true,
      "qualified": true,
      "proposed": true
    }
  ]
}
```

### `heard`
Throttled (`HEARD_MIN_INTERVAL_S`) list of up to `HEARD_MAX_SENT` most recently heard TPMS sensors (paired or unpaired).
```json
{
  "t": "heard",
  "proto": 2,
  "sensors": [
    {
      "sensor_id": "FB0A43E7",
      "model": "Toyota",
      "psi": 32.5,
      "temp": 20.0,
      "rssi": -48.0,
      "battery": "UNKNOWN",
      "age_sec": 3,
      "wheel": null
    }
  ]
}
```

### `ack`
Sent once per command received on `UART_RX`.
```json
{"t": "ack", "proto": 2, "cmd": "PROFILE:CREATE", "ok": true, "error": null, "id": "hilux"}
```

## App -> Daemon Commands (`UART_RX`)

Commands are UTF-8 lines terminated by `\n`.

| Command | Payload | Behavior |
|---|---|---|
| `PING` | — | Post `config` and `state` (and `wizard` if active) |
| `PROFILE:SELECT:<id>` | — | Set active profile, reset mode to `HIGHWAY`/`AUTO`, reset tires |
| `PROFILE:CREATE:{json}` | `{"name","layout","target_psi"}` | Build profile from `LAYOUTS` and `default_thresholds`, generate ASCII id, activate it. `ack` carries `id` |
| `PROFILE:DELETE:<id>` | — | Refuse deleting the last profile. Cancel wizard if it targets this profile |
| `PROFILE:THRESHOLDS:{json}` | `{"id","thresholds":{...}}` | Merge, validate, refuse when invalid (`ack.error` joins validation errors) |
| `PROFILE:TIRES:ROTATE:{json}` | `{"id","pattern"}` | `pattern` must be a key in that layout's `rotations` |
| `PROFILE:SENSOR:MANUAL_BIND:{json}` | `{"id","wheel","sensor_id"}` | Validate wheel and 6–8 hex char `sensor_id` |
| `PROFILE:WIZARD:START:<id>` | — | Start the wake-aware pairing wizard |
| `WIZARD:CONFIRM:<sensor_id>` | — | Bond sensor to current wheel and advance |
| `WIZARD:REJECT:<sensor_id>` | — | Exclude sensor for the rest of this wizard run |
| `WIZARD:SKIP` | — | Advance without bonding (preserves existing binding on completion) |
| `WIZARD:CANCEL` | — | Cancel wizard and return to `MONITOR` |
| `MODE:SET:HIGHWAY` | — | Set `HIGHWAY` (`MANUAL`) |
| `MODE:SET:OFFROAD` | — | Set `OFFROAD` (`MANUAL`); refused if `offroad_enabled` is false |
| `MODE:AUTO` | — | Return `mode_source` to `AUTO` and re-evaluate hysteresis |
