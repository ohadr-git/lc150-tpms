import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { validateThresholds } from "../../web/ui-model.js";

// The same cases are run through the daemon's validator by
// tests/contract/test_stage6a_parity.py; both must agree with "valid".
const fixture = JSON.parse(readFileSync(new URL("../fixtures/threshold_cases.json", import.meta.url), "utf-8"));

function caseThresholds(item) {
  const thresholds = { ...fixture.base, ...item.set };
  for (const key of item.remove || []) delete thresholds[key];
  return thresholds;
}

for (const item of fixture.cases) {
  test(`web threshold rules: ${item.name}`, () => {
    const errors = validateThresholds(caseThresholds(item));
    assert.equal(errors.length === 0, item.valid, JSON.stringify(errors));
  });
}
