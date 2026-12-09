# Stage 7A — WIP CI and test deployment

## Changes

- Added `.github/workflows/wip-tests.yml` for WIP/fix branches and pull requests. It runs the generated-asset check and the full test gate.
- Reworked `.github/workflows/deploy-pages.yml` to test, build and deploy. A push deploys only `main`. A manual run (`workflow_dispatch`) may deploy another branch, which the bench gates use for the per-stage branches `wip/r4-stage-<S>`; the `github-pages` environment's deployment branch policies decide which branches can deploy. Every run passes the full test gate and the private-key scan first.
- **Bench round 2:** the stamped build reaches `app-version.js` as well as `version.json` and the service worker cache name, because `stage_wip_build.py` reuses `build_web.build()`. The phone update path rebuilt in Stage 6B is checked here, the first stage with stamped builds.
- Added `scripts/stage_wip_build.py` to produce a deterministic WIP artifact with an explicit build number and deployment commit.
- Pages deployment now uses the generated WIP artifact and scans it for private-key material.
- Build metadata is written to `build-info.json`, separate from the self-referential version manifest.
- The build script refuses to write into a non-empty output directory.

## Gate

Run `python3 tests/run_stage.py --stage 7A`, push the WIP branch and confirm the workflow passes, then run the phone update checks in `HARDWARE.md`. The `main` live test is Stage 7C.
