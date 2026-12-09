# Stage 7C hardware gate

Follow `MAIN_LIVE_TEST.md` in full: publish to `main`, Pages deploy, Pi install and verifiers, the phone checks from Stages 3B, 5, 6A, 6B and the Stage 7A update path, then the cleanup of bench leftovers.

The Stage 6A checks run only after the owner config has been backed up with a SHA-256 and replaced by the isolated `BENCH` config. Restore the owner config and verify `sha256sum -c` before any other phone check. Replay and phone tests must not read or modify the owner's profiles.

Record results in the "Live test record" table in `SDR_INTEGRATION_HANDOFF.md`. Stop on the first failure. Do the cleanup in section 5 only after every other section passes.
