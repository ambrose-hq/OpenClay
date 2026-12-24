import assert from "node:assert/strict";
import test from "node:test";
import { buildAi, columnName, example, KINDS } from "../app/lib/ai.js";

const form = {
  kind: "text",
  instruction: " Greet {{ name }} ",
  choices: "",
  lowest: "0",
  highest: "100",
  provider: "",
  model: "",
};
const build = (change) =>
  buildAi({ ...form, ...change }, ["name", "Head count"]);

test("each kind becomes the request the server expects", () => {
  assert.deepEqual(build(), {
    instruction: "Greet {{ name }}",
    value_type: "string",
  });
  assert.deepEqual(
    build({ kind: "category", choices: "Good\n\n poor \nGOOD" }).choices,
    ["GOOD", "poor"],
  );
  const score = build({ kind: "score", lowest: "1", highest: "10" });
  assert.deepEqual(
    [score.value_type, score.lowest, score.highest],
    ["number", 1, 10],
  );
  assert.equal(build({ kind: "bool" }).value_type, "bool");
  assert.equal(build({ model: " glm ", provider: "adaption" }).model, "glm");
});

test("mistakes are explained before anything is sent", () => {
  assert.throws(
    () => build({ instruction: "Greet them" }),
    /at least one column/,
  );
  assert.throws(() => build({ instruction: "Hi {{nmae}}" }), /“nmae”/);
  assert.throws(
    () => build({ kind: "category", choices: "One" }),
    /two categories/,
  );
  assert.throws(
    () => build({ kind: "score", highest: "0" }),
    /above the lowest/,
  );
});

test("examples work with any column, and names are made safe", () => {
  for (const [kind] of KINDS)
    build({
      kind,
      instruction: example(kind, "Head count"),
      choices: "A\nB",
    });
  assert.equal(columnName(" First line! "), "First_line");
  assert.equal(columnName("2 words"), "words");
  assert.equal(columnName("123"), "");
});
