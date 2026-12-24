import assert from "node:assert/strict";
import test from "node:test";
import { change, day, watching } from "../app/lib/signals.js";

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
  assert.deepEqual(change({ old: 1, new: 2 }, "staff"), {
    about: "staff",
    was: "1",
    is: "2",
  });
});

test("an event keeps its own date in every time zone", () => {
  assert.match(day("2026-05-01"), /1/);
  assert.doesNotMatch(day("2026-05-01"), /30/);
});
