import assert from "node:assert/strict";
import { test } from "node:test";
import { changeText, parseAnswer } from "../app/lib/answers.js";

test("reads an answer in the column's type", () => {
  assert.equal(parseAnswer("number", " 1,250 "), 1250);
  assert.equal(parseAnswer("bool", "false"), false);
  assert.deepEqual(parseAnswer("list", "SOC 2, HIPAA,"), ["SOC 2", "HIPAA"]);
  assert.equal(parseAnswer("string", " Berlin "), "Berlin");
});

test("refuses an answer it cannot read", () => {
  assert.throws(() => parseAnswer("number", "about 50"), /number/);
  assert.throws(() => parseAnswer("string", "  "), /right answer/);
});

test("explains every kind of change", () => {
  assert.equal(changeText(null), "First answer");
  assert.equal(changeText({ kind: "initial" }), "First answer");
  assert.match(
    changeText({ kind: "source_changed", scheduled: true }),
    /scheduled refresh/,
  );
  assert.equal(
    changeText({ kind: "source_changed" }, "reasoning"),
    "A fact behind it changed",
  );
  assert.match(changeText({ kind: "user_correction" }), /person/);
});
