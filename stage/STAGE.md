# Stage 7B — Service identity and config migration

## Changes

- The daemon runs as a dedicated `lc150-tpms` system user, with supplementary group `bluetooth`. It no longer runs as root.
- Runtime config moves to `/var/lib/lc150-tpms/tpms_config.json` (mode 0600, owned by the service user). The legacy boot-partition config is imported once and never modified.
- Added `scripts/migrate_config.py`: repairs legacy input through the explicit conversion path with the final 12-profile/24-character caps, prints a per-profile repair report, never overwrites a valid target, and supports `--dry-run`. It refuses to initialize sample data unless `--initialize-defaults` is passed.
- `scripts/deploy.sh` completes all fallible preflight and preparation steps before stopping the running daemon.
- Added a D-Bus policy (`/etc/dbus-1/system.d/lc150-tpms.conf`) that explicitly allows the service user to send to and receive from `org.bluez`. It grants nothing beyond the defaults: BlueZ 5.82's own `bluetooth.conf` already lets every user send to `org.bluez`, and the dbus 1.16 system policy lets every user receive method calls. It does not restrict other users. Access control is the bond check from Stage 3B.
- **Bench round 2:** `HARDWARE.md` redeploys a WIP Pages build if needed and repeats the Stage 5 ten-reconnect first-line check with the daemon running as `lc150-tpms`.
- systemd hardening: `NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome=read-only`, `PrivateTmp`, empty capability sets, and an address-family allowlist.
- Deploy fails closed if the service user cannot read the checkout. Pi OS home directories are often 0700, so install under `/opt/lc150-tpms`.
- **Round 4:** re-applied on the round-4 stages. `migrate_config.py` applies the final caps through the explicit repair path: more than 12 profiles are refused, names over 24 characters are trimmed, and off-road is disabled when its legacy thresholds cannot validate. `HARDWARE.md` deploys the web build from the per-stage branch `wip/r4-stage-7B`.

## Gate

Run `python3 tests/run_stage.py --stage 7B`, then the fail-closed Pi verifier in `HARDWARE.md`. If BlueZ refuses the non-root daemon, stop and report. Do not revert to root as a workaround.
