import assert from "node:assert/strict";
import test from "node:test";
import { describe, formFor } from "../app/lib/tools.js";
import { blank, buildWeb, webForm } from "../app/lib/web.js";

const form = {
  name: "Main market",
  prompt: " Who buys from {{ company }}? ",
  input_field: "domain",
  value_type: "string",
  several: false,
  answers: [blank(), blank()],
  checker: true,
  provider: "",
  model: "",
};
const several = {
  ...form,
  several: true,
  answers: [
    { prompt: "Who leads it?", value_type: "string", name: "The boss" },
    { prompt: "When did it start?", value_type: "number", name: "Founded" },
  ],
};
const columns = ["domain", "company"];

test("one question asks for one kind of answer", () => {
  assert.deepEqual(buildWeb(form, columns), {
    name: "Main_market",
    source: "web",
    prompt: "Who buys from {{ company }}?",
    input_field: "domain",
    checker: true,
    value_type: "string",
  });
  assert.throws(() => buildWeb(form, ["domain"]), /“company”/);
  assert.throws(() => buildWeb({ ...form, name: "1" }, columns), /letter/);
});

test("several questions each get a column", () => {
  const body = buildWeb(several, columns);
  assert.deepEqual(
    body.answers.map((a) => a.name),
    ["The_boss", "Founded"],
  );
  assert.equal(body.value_type, undefined);
  const answers = [several.answers[0], several.answers[0]];
  assert.throws(() => buildWeb({ ...several, answers }, columns), /once/);
  answers[1] = { ...answers[1], name: "Other", prompt: "Is {{x}} big?" };
  assert.throws(() => buildWeb({ ...several, answers }, columns), /“x”/);
});

test("a saved question fills the form and saves back the same", () => {
  for (const start of [form, several]) {
    const saved = {
      ...buildWeb({ ...start, provider: "openai", model: "m" }, columns),
      params: {},
      checker_model: "c",
      checker_provider: "adaption",
    };
    assert.deepEqual(buildWeb(webForm(saved), columns, saved), saved);
    assert.equal(formFor({ source: "web", definition: saved }), "web");
    const unchecked = { ...webForm(saved), checker: false };
    assert.equal("checker_model" in buildWeb(unchecked, columns, saved), false);
  }
});

test("an answer says which question it came from", () => {
  const column = { source: "answer", definition: { column: "facts" } };
  assert.equal(describe(column), "One answer from facts");
  assert.equal(formFor(column), undefined);
});
