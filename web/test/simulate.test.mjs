import assert from "node:assert/strict";
import { test } from "node:test";
import { money } from "../app/lib/format.js";
import {
  optionText,
  tippingText,
  unansweredText,
  withThreshold,
} from "../app/lib/simulate.js";

const result = {
  column: "fit",
  spec: { formula: "size >= minimum" },
  params: { minimum: 200, region: "US" },
};

test("moves a named parameter and keeps the others", () => {
  assert.deepEqual(
    withThreshold(result, { parameter: "minimum", value: 120 }),
    {
      name: "fit",
      formula: "size >= minimum",
      params: { minimum: 120, region: "US" },
    },
  );
});

test("moves a number written into the formula", () => {
  const option = {
    parameter: null,
    variable: "trial_threshold",
    formula: "size >= trial_threshold and size < 900",
    value: 120,
  };
  assert.equal(
    withThreshold({ ...result, params: {} }, option).formula,
    "size >= 120 and size < 900",
  );
});

test("describes the range and what happens at each edge", () => {
  const t = {
    fact: "size",
    minimum: 121,
    maximum: 430,
    decrease: { first_change: 120, gained: 1, lost: 0 },
    increase: { first_change: 431, gained: 0, lost: 2 },
  };
  assert.equal(
    tippingText(t),
    "can move between 121 and 430 without changing the list. At 120, 1 account joins. At 431, 2 accounts drop out.",
  );
  assert.equal(
    tippingText({ ...t, minimum: null, decrease: null }),
    "can go up to 430 without changing the list. At 431, 2 accounts drop out.",
  );
  assert.equal(
    tippingText({ minimum: null, maximum: null }),
    "can take any value without changing the list.",
  );
});

test("describes each way to reach a target", () => {
  assert.equal(
    optionText({
      kind: "threshold",
      parameter: "minimum",
      current: 200,
      value: 120,
      gained: 1,
    }),
    "Change minimum from 200 to 120: adds 1 account",
  );
  assert.equal(
    optionText({ kind: "accept", count: 38 }, 50),
    "Accept 38 accounts, 12 short of your target",
  );
});

test("money never shows scientific notation", () => {
  assert.equal(money("0E-8"), "$0");
  assert.equal(money("0.0000004"), "<$0.0001");
  assert.equal(money("1234.5"), "$1,234.5");
  assert.equal(money(null), "Unknown");
});

test("says how many accounts have no answer to judge", () => {
  assert.equal(
    unansweredText(1),
    "1 account can’t qualify, because a column this rule reads was skipped or found nothing for it.",
  );
  assert.match(unansweredText(2), /^2 accounts .* for them\.$/);
});
