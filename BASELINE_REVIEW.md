# Baseline review

Baseline: `11dbbe25cbf936dbfd41c3a1ee242274584352a3`. Static review only; no Pi or phone execution.

## System state

The baseline is a simulator. `MOCK_MODE = True` does not select a receiver and no radio input exists. The daemon generates pressure values, while the PWA renders them and sends profile/configuration commands.

## Principal findings

1. **Private key exposure:** `scripts/deploy.sh` writes `web/key.pem`; the root-run web service serves the whole `web/` directory on all interfaces. The key is downloadable.
2. **Unauthenticated BLE control:** characteristic writes do not require an encrypted/bonded link. Nearby clients can alter configuration.
3. **No monitoring alerts:** threshold fields are stored but never evaluated. Cards are always `ok` or `offroad`; there is no low-pressure, temperature or stale alert.
4. **False freshness:** `last_seen` is set only when tire data is reset. The UI reports time since reset, not time since a reading.
5. **Notification interleaving:** timer, command and subscription threads can emit multi-chunk notifications concurrently without a transmission lock.
6. **Unsafe config handling:** malformed JSON is replaced with defaults and persisted. Valid but partial config is accepted without validation. Sensor-ID case differs between built-in and example config.
7. **Connection lifecycle defects:** the button labeled `DISCONNECT` reconnects; there is no disconnect handler or stale-LIVE handling. Notifications are started before the value listener is attached.
8. **False save success:** commands have no acknowledgement. The threshold UI displays `SAVED` even offline or when the daemon rejects the write.
9. **Profile/UI defects:** create-profile opens a hub from stale state; generated IDs can collide; rotation tools are layout-unaware; unit selectors do not reflect stored units.
10. **Deployment mismatch:** deploy computes its repository path but units hardcode `/home/pi/lc150-tpms`; both services run as root.

## Scope boundary

The later live-SDR branch is not restored wholesale. RF decoding requires verified hardware/protocol evidence. The WIP build creates the infrastructure, receiver boundary and test harness needed before that integration.
