# Radio lab

The radio lab is a bench tool on `feat/radio-lab`. It does not change the
production receiver, pairing wizard, profiles, or stored vehicle config.

## Control path

The phone opens `web/bench/radio-lab.html` and connects with Web Bluetooth.
The page is the only on-site control surface. The Pi daemon owns one `rtl_433`
child process and writes the session files. No LAN web listener is used.

The page registers `sw.js`, so one online load caches it for offline use.

## Configuration

Set these before leaving the desk. The defaults are receive-only.

| Variable | Default | Meaning |
|---|---|---|
| `TPMS_RADIO_LAB_DIR` | `<config directory>/radio-lab` | Session root |
| `TPMS_RTL_433` | `rtl_433` | Executable path |
| `TPMS_RADIO_LAB_DEVICE` | `0` | RTL-SDR device index or serial |
| `TPMS_RADIO_LAB_FREQUENCY_HZ` | `433920000` | Centre frequency |
| `TPMS_RADIO_LAB_SAMPLE_RATE` | `250000` | Sample rate |
| `TPMS_RADIO_LAB_PROTOCOLS` | empty, all decoders | Comma-separated decoder numbers |
| `TPMS_RADIO_LAB_GAIN` | automatic | Tuner gain in dB |
| `TPMS_RADIO_LAB_MIN_FREE_BYTES` | `16777216` | Free-space floor before start |

The controller builds an argument list and never invokes a shell.

## Session files

Each start creates `<session-id>/` below the session root.

| File | Contents |
|---|---|
| `session.json` | State, settings, selected sensor, counts, and errors |
| `readings.jsonl` | Every decoded frame, timestamps, display fields, and raw JSON |
| `events.jsonl` | Lifecycle, selection, malformed input, and storage events |
| `raw.log` | Every stdout line, including undecodable lines |
| `radio.log` | `rtl_433` stderr |

Readings and events are flushed and synced as they are written. Metadata uses
an atomic replace. A power cut can still lose the latest data.

Only TPMS frames with valid 6–8 digit hexadecimal IDs appear as selectable
sensors. Other decoded frames stay in the recordings. Selecting an ID filters
the HTML only; recording continues for every frame.

## Commands

| Command | Effect |
|---|---|
| `radio_lab.start` | Start one radio process and session |
| `radio_lab.select` | Record the chosen sensor ID |
| `radio_lab.status` | Read state, settings, errors, and discovered sensors |
| `radio_lab.recent` | Read a bounded display window |
| `radio_lab.stop` | Stop the process and finish the session |

Start and stop are idempotent. A second start returns the active session.
Status and recent are read-only protocol commands.

## Vehicle procedure

1. Power the Pi and V3.
2. Open the cached HTML.
3. Tap Connect if needed.
4. Tap `START TEST`.
5. Wait for discovered sensor IDs.
6. Tap one ID to follow it.
7. Tap `STOP TEST` when finished.

No terminal, SSH, or agent access is needed at the vehicle. If BLE drops, the
radio and recording continue. Reconnect from the page to see current state.

## Recovery and rollback

A daemon restart marks an unfinished session `interrupted` on the next start.
No session is deleted automatically. Stop returns the existing session when
it is already complete.

After the bench work, restore the previous daemon during an approved
maintenance window. Leave the session directory in place for analysis.

The analysis runs outside the Pi after SSH retrieval. Reports should use
sensor aliases rather than real IDs.