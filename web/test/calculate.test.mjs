import assert from "node:assert/strict";
import test from "node:test";
import { buildCalculation, EXAMPLES, named } from "../app/lib/calculate.js";

test("a formula must use columns that exist", () => {
  const build = (formula) =>
    buildCalculation({ formula, value_type: "number" }, ["Head count"]);
  assert.deepEqual(build(" {{ Head count }} * 2 "), {
    formula: "{{ Head count }} * 2",
    value_type: "number",
  });
  assert.throws(() => build("1 + 1"), /at least one column/);
  assert.throws(() => build("{{staff}}"), /“staff”/);
});

test("names are made safe, and every example uses a column", () => {
  assert.equal(named({ formula: "x" }, "Lead score").name, "Lead_score");
  assert.throws(() => named({}, "123"), /letter/);
  for (const [, formula] of EXAMPLES) assert.match(formula, /\{\{.+?\}\}/);
});
