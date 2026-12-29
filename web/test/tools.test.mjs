import assert from "node:assert/strict";
import test from "node:test";
import { aiForm, buildAi } from "../app/lib/ai.js";
import { buildRequest, requestForm } from "../app/lib/http.js";
import {
  changed,
  describe,
  edits,
  findRows,
  formFor,
  newRow,
  rowName,
  stillToSave,
  usedBy,
} from "../app/lib/tools.js";

test("each kind of column is named, and opens the form that can change it", () => {
  const cases = [
    [{ source: "ai", definition: {} }, "Written by AI", "ai"],
    [{ source: "web", definition: {} }, "Researched on the web", "web"],
    [
      { source: "pdl", definition: { waterfall: ["pdl", "web"] } },
      "Tries several sources",
      "research",
    ],
    [
      { kind: "reasoning", definition: { formula: "a > 1" } },
      "Yes or no, by formula",
      "rule",
    ],
    [
      { kind: "reasoning", definition: { prompt: "Fit?" } },
      "Yes or no, judged by AI",
      "rule",
    ],
    [{ source: "contacts", definition: {} }, "Finds people", undefined],
    [{ source: "lookup", definition: {} }, "From another table", undefined],
    [{ definition: null }, "Older column", undefined],
  ];
  for (const [column, text, form] of cases) {
    assert.equal(describe(column), text);
    assert.equal(formFor(column), form);
  }
});

test("an edited rule keeps what was not changed", () => {
  const rule = { name: "fit", formula: "staff > most", params: { most: 5 } };
  assert.deepEqual(changed(rule, { params: { most: "12.5" } }), {
    ...rule,
    params: { most: 12.5 },
  });
  assert.throws(() => changed(rule, { params: { most: " " } }), /number/);
  const checked = {
    name: "staff",
    prompt: "How many?",
    checker: true,
    checker_model: "m",
    checker_provider: "openai",
  };
  assert.deepEqual(changed(checked, { prompt: "Count?", checker: false }), {
    name: "staff",
    prompt: "Count?",
  });
  assert.throws(
    () => changed({ prompt: "Fit?", depends_on: ["a"] }, { depends_on: [] }),
    /at least one/,
  );
});

test("a saved AI column fills the form and saves back the same", () => {
  const all = [
    { instruction: "Greet {{a}}", value_type: "string" },
    { instruction: "Sort {{a}}", value_type: "string", choices: ["X", "Y"] },
    { instruction: "Rate {{a}}", value_type: "number", lowest: 0, highest: 9 },
    { instruction: "List {{a}}", value_type: "list" },
  ].map((c) => ({ ...c, provider: "openai", model: "m" }));
  for (const saved of all)
    assert.deepEqual(buildAi(aiForm({ ...saved, name: "x" }), ["a"]), saved);
  // The form has no way to show these, so it must not change them quietly.
  assert.equal(aiForm({ instruction: "{{a}}", value_type: "date" }), undefined);
  assert.equal(
    aiForm({ instruction: "{{a}}", value_type: "number" }),
    undefined,
  );
});

test("a saved request fills the form and saves back the same", () => {
  const key = "{{secret.key_api_acme_com}}";
  const url = "https://api.acme.com/x";
  for (const saved of [
    { url: url + "?d={{domain}}", method: "GET", headers: {} },
    { url, method: "GET", headers: { Accept: "a:b", "X-Key": key } },
    { url, method: "GET", headers: { Authorization: "Bearer " + key } },
    { url: `${url}?d={{domain}}&my+key=${key}`, method: "GET", headers: {} },
    { url: `${url}?key=${key}#top`, method: "GET", headers: {} },
    {
      url,
      method: "POST",
      headers: { "X-Key": "{{secret.other}}" },
      body: { a: ["{{domain}}"] },
    },
  ]) {
    const back = buildRequest(requestForm(saved));
    // In an address, + and %20 both mean a space.
    back.url = back.url.replace("my%20key", "my+key");
    assert.deepEqual(back, saved);
  }
});

test("a page says which of its other forms are not saved yet", () => {
  assert.equal(stillToSave([]), "");
  assert.equal(
    stillToSave(["What it does"]),
    "Not saved yet: “What it does”. Your changes are still here.",
  );
  assert.equal(
    stillToSave(["Column name", "When it runs"]),
    "Not saved yet: “Column name” and “When it runs”. Your changes are still here.",
  );
});

test("deleting says what still uses a column", () => {
  const none = { columns: [], views: [], scheduled: false };
  assert.equal(usedBy(none), undefined);
  assert.equal(
    usedBy({ columns: ["fit"], views: ["Best"], scheduled: true }),
    "Used by fit, the saved view “Best”, and the schedule. Change or remove that first.",
  );
  assert.equal(
    usedBy({
      columns: [],
      views: [],
      scheduled: false,
      auto_run: true,
      lookups: [{ table_name: "People", column_name: "size" }],
    }),
    "Used by automatic runs and size in the table “People”. Change or remove that first.",
  );
});

test("rows are found, named, changed and added", () => {
  const rows = [
    { id: 1, inputs: { name: "Acme", site: "acme.com" } },
    { id: 2, inputs: { name: null, site: "beta.io" } },
  ];
  assert.deepEqual(
    findRows(rows, " BETA").map((r) => r.id),
    [2],
  );
  assert.equal(findRows(rows, " ").length, 2);
  assert.equal(rowName(rows[1], ["name", "site"]), "beta.io");
  assert.equal(rowName({ id: 3, inputs: {} }, ["name"]), "Row 3");
  assert.deepEqual(edits(rows[1], { name: "", site: "beta.com" }), {
    site: "beta.com",
  });
  const made = newRow(["name", "site"], "site", {
    name: 'A "b", c',
    site: "a.com",
  });
  assert.equal(made.csv_text, '"name","site"\n"A ""b"", c","a.com"\n');
  assert.throws(() => newRow(["site"], "site", { site: " " }), /site/);
});
