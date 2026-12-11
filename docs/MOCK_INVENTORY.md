# Mock and simulation inventory

Every piece of code that fakes radio input carries a `MOCK-SDR:<id>` marker (a `#` comment in Python and JavaScript, `<!-- -->` in HTML). This table lists every marker. `tests/contract/test_mock_inventory.py` fails if a marker is missing from the table or a table entry has no marker, so the list cannot drift.

Action meanings:

- **remove-before-live**: must be deleted or replaced before the real SDR receiver is used in production.
- **keep-dev**: stays for development and tests; never selected by default and always labeled in the UI.

| ID | File | What it fakes | Replace with | Action |
|---|---|---|---|---|
| `simulated-receiver` | `daemon/tpms_receiver.py` (`SimulatedReceiver`) | Random pressures for mapped sensors; fake learn frames with new IDs | Nothing; the live receiver supplies real frames | keep-dev |
| `replay-receiver` | `daemon/tpms_receiver.py` (`ReplayReceiver`) | Recorded or synthetic JSONL frames | Nothing; used for regression tests with captured frames | keep-dev |
| `dev-receiver-selection` | `daemon/tpms_ble_daemon.py` (`configure_receiver`) | Allows `TPMS_RECEIVER=simulated` and `replay` | Add the `live` branch beside them | keep-dev |
| `wizard-first-unassigned-policy` | `daemon/tpms_wizard.py` (`FirstUnassignedPolicy`) | Proposes the first unknown sensor ID heard, then waits for Confirm or Skip | A live policy that confirms the target tyre (for example pressure drop plus signal strength plus repeated frames) | keep-dev |
| `learn-policy-selection` | `daemon/tpms_ble_daemon.py` (`make_learn_policy`) | Always returns the mock policy | Return the live policy when `receiver_source == "live"` | remove-before-live |
| `detect-button` | `web/index.html` (`#btn-detect`) | Button that asks the simulator for a fake detect frame | Nothing; it is hidden unless the wizard payload reports `detect_supported` | keep-dev |
| `detect-request` | `web/app.js` (`requestDetect`) | Sends `wizard.request_detect` | Nothing; the daemon refuses it for non-simulated sources | keep-dev |

## Removal procedure when the SDR receiver is written

1. Add `LiveReceiver` in `daemon/tpms_receiver.py` with the contract in `SDR_INTEGRATION_HANDOFF.md`.
2. Add the `live` branch in `configure_receiver`.
3. Add a live `LearnPolicy` in `daemon/tpms_wizard.py` and return it from `make_learn_policy` for `live`.
4. Delete every `remove-before-live` marker and the code it labels, and its row in this table.
5. Run the full gate. `test_mock_inventory.py` must pass, and `grep -rn "MOCK-SDR:" daemon web` must list only `keep-dev` IDs.
