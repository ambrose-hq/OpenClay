import assert from "node:assert/strict";
import test from "node:test";
import { change, columnName, day, watching } from "../app/lib/signals.js";

test("keeps only watches a chosen column allows", () => {
  const table = {
    columns: [
      { id: 1, signals: ["funding", "news"] },
      { id: 2, signals: ["job_change"] },
      { id: 3, signals: [] },
    ],
  };
  const watches = { 1: "funding", 2: "job_change", 3: "news", 9: "news" };
  assert.deepEqual(watching(watches, table, []), [
    { column_id: 1, kind: "funding" },
    { column_id: 2, kind: "job_change" },
  ]);
  assert.deepEqual(watching({ ...watches, 1: "" }, table, [1, 3]), []);
});

test("says what changed", () => {
  const person = { name: "Ada Obi", title: "Head of Sales", company: "a.org" };
  const alert = { signal: "job_change", old: person };
  assert.deepEqual(
    change({ ...alert, new: { ...person, title: "CRO" } }, "c"),
    {
      about: "Ada Obi",
      was: "Head of Sales",
      is: "CRO",
    },
  );
  assert.equal(
    change({ ...alert, new: { ...person, company: "b.org" } }, "c").is,
    "Head of Sales at b.org",
  );
  assert.deepEqual(
    change({ signal: "new_hire", old: null, new: person }, "c"),
    {
      about: "Ada Obi",
      was: "",
      is: "Head of Sales",
    },
  );
  assert.deepEqual(change({ old: 1, new: 2 }, "staff"), {
    about: "staff",
    was: "1",
    is: "2",
  });
});

/** What one alert shows, with a check that both sides never read the same. */
function shown(old, now) {
  const text = change({ old, new: now }, "Contacts");
  assert.notEqual(text.was, text.is);
  return [text.about, text.was, text.is];
}

test("a change in a list of people says who, and what differs", () => {
  const sam = {
    name: "Sam Lee",
    title: "VP Sales",
    email: "sam@a.org",
    source: "hunter",
    confidence: 90,
    cost: "0.01",
  };
  const ann = { ...sam, name: "Ann Poe", title: "CTO", email: "ann@a.org" };
  assert.deepEqual(shown([sam, ann], [sam, { ...ann, email: "ap@a.org" }]), [
    "Contacts",
    "Ann Poe, ann@a.org",
    "Ann Poe, ap@a.org",
  ]);
  // The check column is optional, so it can be new.
  assert.deepEqual(shown([sam], [{ ...sam, email_status: "invalid" }]), [
    "Contacts",
    "Sam Lee, address not checked",
    "Sam Lee, address does not work",
  ]);
  assert.deepEqual(
    shown([sam], [{ ...sam, title: "CRO", email: "s@a.org" }])[2],
    "Sam Lee, CRO, s@a.org",
  );
  // The first person is the same, so the short text of the list would be too.
  const bob = { ...sam, name: "Bob Ray", title: "", email: "bob@a.org" };
  assert.deepEqual(shown([sam, ann], [sam, bob]), [
    "Contacts",
    "Ann Poe, CTO",
    "Bob Ray",
  ]);
  assert.deepEqual(shown([sam, ann], [sam]).slice(1), [
    "Ann Poe, CTO",
    "No longer in the list",
  ]);
  assert.deepEqual(shown([sam], [sam, ann]).slice(1), [
    "",
    "New: Ann Poe, CTO",
  ]);
  assert.deepEqual(shown(null, [ann]).slice(1), ["", "New: Ann Poe, CTO"]);
  assert.deepEqual(shown([ann], []).slice(1), [
    "Ann Poe, CTO",
    "No longer in the list",
  ]);
});

test("what an alert cannot name is one plain line", () => {
  const sam = {
    name: "Sam Lee",
    title: "VP",
    email: "s@a.org",
    source: "hunter",
    cost: "0.01",
  };
  assert.deepEqual(shown([sam], [{ ...sam, cost: "0.02" }]).slice(1), [
    "",
    "Details changed",
  ]);
  const ann = { ...sam, name: "Ann Poe" };
  assert.deepEqual(shown([sam, ann], [ann, sam]).slice(1), [
    "",
    "Details changed",
  ]);
  // Two people with one name cannot be told apart.
  assert.deepEqual(
    shown([sam, sam], [sam, { ...sam, email: "t@a.org" }]).slice(1),
    ["", "Details changed"],
  );
  // Text and a number, or spaces that a page does not show.
  assert.deepEqual(shown("12", 12).slice(1), ["", "Details changed"]);
  assert.deepEqual(shown("a  b", "a b ").slice(1), ["", "Details changed"]);
  assert.deepEqual(shown(["a, b"], ["a", "b"]).slice(1), [
    "",
    "Details changed",
  ]);
  assert.equal(shown("Acme", null)[2], "No answer now");
});

test("a long list shows only what came and went", () => {
  const many = Array.from({ length: 40 }, (_, i) => "Product " + i);
  assert.deepEqual(shown(many, [...many, "Bolt"]).slice(1), ["", "New: Bolt"]);
  assert.deepEqual(shown(many, ["Bolt", ...many.slice(1)]).slice(1), [
    "Product 0",
    "Bolt",
  ]);
  assert.equal(
    shown(many, many.slice(0, 30))[1],
    "Product 30, Product 31, Product 32, Product 33, Product 34 and 5 more",
  );
  // A short one is easier to read whole.
  assert.deepEqual(shown(["a"], ["a", "b"]).slice(1), ["a", "a, b"]);
});

test("an event keeps its own date in every time zone", () => {
  assert.match(day("2026-05-01"), /1/);
  assert.doesNotMatch(day("2026-05-01"), /30/);
});

test("names a column after its question", () => {
  const question = "Has the company opened a new office in Germany?";
  assert.equal(columnName(question, []), "opened_new_office_germany");
  assert.equal(
    columnName(question, ["Opened_new_office_germany"]),
    "opened_new_office_germany_2",
  );
  assert.equal(columnName("2026 plans?", []), "plans");
  assert.equal(columnName("上市了吗", ["domain"]), "question");
});

test("a list of other things with names keeps its details", () => {
  const plan = (price) => [{ name: "Pro", price }];
  const { was, is } = change({ old: plan(10), new: plan(12) }, "plans");
  assert.match(was, /10/);
  assert.match(is, /12/);
});
