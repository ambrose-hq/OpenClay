import assert from "node:assert/strict";
import { test } from "node:test";
import {
  cellOrder,
  checkText,
  heading,
  isWeak,
  rejected,
  show,
  verdict,
  weakCounts,
} from "../app/lib/format.js";

const fact = { id: 1, kind: "research" };
const rule = { id: 2, kind: "reasoning" };

test("an answer is weak only when there is one", () => {
  const row = { weak: [1, 2, 3, 4], values: { 1: 0, 2: false, 3: null } };
  assert.equal(isWeak(row, fact), true);
  assert.equal(isWeak(row, rule), true);
  assert.equal(isWeak(row, { id: 3 }), false);
  assert.equal(isWeak(row, { id: 4 }), false);
  assert.equal(isWeak({ weak: [1], values: { 1: "" } }, fact), false);
  assert.equal(isWeak({ weak: [2], values: { 1: 5 } }, fact), false);
  assert.equal(isWeak({ values: { 1: 5 } }, fact), false);
});

test("a weak yes is never marked as a yes", () => {
  assert.equal(verdict(rule, true), true);
  assert.equal(verdict(rule, true, false), true);
  assert.equal(verdict(rule, true, true), "weak");
  assert.equal(verdict(rule, false, true), false);
  assert.equal(verdict(fact, true, true), undefined);
  assert.equal(verdict(rule, null, true), undefined);
});

test("counts weak answers for each column", () => {
  const rows = [
    { weak: [1, 2], values: { 1: 5, 2: true } },
    { weak: [1], values: { 1: 7, 2: false } },
    { weak: [2], values: { 1: 7 } },
    { values: { 1: 7 } },
  ];
  assert.deepEqual(weakCounts({ columns: [fact, rule, { id: 3 }], rows }), {
    1: 2,
    2: 1,
    3: 0,
  });
});

test("says what the checker decided about a quote", () => {
  const web = "https://a.example/about";
  const check = (flagged, reason) => ({ url: web, check: { flagged, reason } });
  assert.equal(
    checkText(check(true, "It is about <b>another</b> company.")),
    "The checker did not accept this quote: It is about <b>another</b> company.",
  );
  assert.equal(
    checkText(check(true, "Invalid checker verdict")),
    "The checker gave no clear answer",
  );
  assert.equal(
    checkText(check(false, "Clear.")),
    "The checker accepted this quote",
  );
  assert.equal(checkText({ url: web }), "Not checked");
  assert.equal(checkText({ url: "HTTP://a.example" }), "Not checked");
  assert.equal(checkText({ url: "input:https://a.example" }), undefined);
  assert.equal(checkText({ url: "input:count" }), undefined);
  assert.equal(
    checkText({ url: "input:count", check: { flagged: false } }),
    "The checker accepted this quote",
  );
});

test("one rejected quote is enough to make an answer weak", () => {
  const ok = { check: { flagged: false } };
  assert.equal(rejected([ok, { check: { flagged: true } }]), true);
  assert.equal(rejected([ok, {}]), false);
  assert.equal(rejected([]), false);
});

test("puts answers before tags and notes, and first on a phone", () => {
  const table = { fields: ["company", "domain"], columns: [fact, rule] };
  const names = (phone, notes) =>
    cellOrder(table, phone, notes).map((c) => c.field ?? c.column?.id ?? c.key);
  assert.deepEqual(names(false, true), [
    "company",
    "domain",
    1,
    2,
    "tags",
    "note",
  ]);
  assert.deepEqual(names(true, true), [
    "company",
    1,
    2,
    "domain",
    "tags",
    "note",
  ]);
  assert.deepEqual(names(true, false), ["company", 1, 2, "domain", "tags"]);
  // A field can have the same name as a column, a note or the tags.
  const keys = cellOrder(
    { fields: ["1", "tags", "note"], columns: [fact] },
    true,
    true,
  ).map((c) => c.key);
  assert.equal(new Set(keys).size, keys.length);
});

test("plain lists read as text, and other lists keep their details", () => {
  assert.equal(show(["Oslo", 7, "Rome"]), "Oslo, 7, Rome");
  assert.equal(show([{ name: "Ann" }]), '[{"name":"Ann"}]');
  assert.equal(show([]), "[]");
  assert.equal(show(undefined), "—");
  assert.equal(show(0), "0");
  assert.equal(show(true), "Yes");
  assert.equal(show(false), "No");
});

test("only people from a people search read as people", () => {
  const jane = {
    name: "Jane Doe",
    title: "Head of Sales",
    email: "jane@acme.com",
    source: "hunter",
    cost: "0.03",
  };
  assert.equal(show([jane]), "Jane Doe, Head of Sales");
  assert.equal(show([jane, jane, jane]), "Jane Doe, Head of Sales and 2 more");
  assert.equal(show([{ ...jane, source: "apollo", title: "" }]), "Jane Doe");
  // Everything else is the same text as before.
  for (const other of [
    jane,
    [jane, "Ann Lee"],
    [jane, null],
    [jane, { name: "Ann Lee" }],
    [{ ...jane, source: "crm" }],
    [{ ...jane, source: undefined }],
    [{ ...jane, name: null }],
    [[jane]],
    [{ name: "Acme", source: "web" }],
    [null],
    null,
    {},
  ])
    assert.equal(show(other), JSON.stringify(other));
  // An answer that a person corrected.
  assert.equal(show(["Ann Lee"]), "Ann Lee");
  assert.equal(show(["Ann Lee", "Bo Li"]), "Ann Lee, Bo Li");
});

test("a column name reads as a heading", () => {
  const names = {
    good_fit: "Good fit",
    company: "Company",
    head__office_city: "Head office city",
    "First Name": "First Name",
    iOS_users: "iOS users",
    CEO: "CEO",
    état: "État",
    _: "_",
    "2024_sales": "2024 sales",
  };
  for (const [name, text] of Object.entries(names))
    assert.equal(heading(name), text);
});
