// Bridge for tests/contract/test_stage6a_parity.py. It runs the real web UI
// helpers on input the real daemon produced or will validate.
//
//   node ui-contract-check.mjs layouts
//     Prints the web layout table (asset and wheels per layout).
//   node ui-contract-check.mjs new-profiles <file>
//     <file> holds [{id, name, layout, target}]; prints the createProfilePayload
//     result for each, which the daemon must accept.
//   node ui-contract-check.mjs hub <file>
//     <file> holds {list, profile}: a profile.list result and a profile.get
//     profile. Prints what the profile screens would show for them.

import { readFileSync } from "node:fs";

import {
  LAYOUTS,
  batteryLabel,
  configStatusBanner,
  createProfilePayload,
  hubSensorRows,
  profileRows,
  thresholdFormValues,
  validateThresholds,
} from "../../web/ui-model.js";

const [mode, path] = process.argv.slice(2);
const input = () => JSON.parse(readFileSync(path, "utf-8"));

if (mode === "layouts") {
  console.log(JSON.stringify(LAYOUTS));
} else if (mode === "new-profiles") {
  const profiles = input().map((item) => createProfilePayload({
    id: item.id,
    name: item.name,
    layout: item.layout,
    targetPsi: item.target,
  }));
  console.log(JSON.stringify(profiles));
} else if (mode === "hub") {
  const { list, profile } = input();
  console.log(JSON.stringify({
    rows: profileRows(list),
    sensors: hubSensorRows(profile),
    form: thresholdFormValues(profile.thresholds),
    thresholdErrors: validateThresholds(profile.thresholds),
  }));
} else if (mode === "status") {
  const { status, saveStatus } = input();
  console.log(JSON.stringify({ banner: configStatusBanner(status, saveStatus) }));
} else if (mode === "battery") {
  console.log(JSON.stringify(input().map((value) => batteryLabel(value))));
} else {
  throw new Error(`unknown mode: ${mode}`);
}
