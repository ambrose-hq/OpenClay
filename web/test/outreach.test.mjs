import assert from "node:assert/strict";
import test from "node:test";
import {
  alertRule,
  byReason,
  chooseRows,
  compare,
  contactColumns,
  pace,
  portion,
  readRule,
} from "../app/lib/outreach.js";

const table = {
  columns: [
    { id: 1, name: "fit", value_type: "bool" },
    { id: 2, name: "contacts", value_type: "list" },
    { id: 3, name: "products", value_type: "list" },
  ],
  rows: [
    { id: 10, tags: ["EU"], weak: [], values: { 1: true, 2: [], 3: ["a"] } },
    {
      id: 11,
      tags: ["a:b"],
      weak: [1],
      values: { 1: false, 2: [{ email: "x@y.z" }] },
    },
    { id: 12, tags: [], weak: [1], values: { 1: true } },
  ],
};

test("chooses rows by answer or segment, without the ones left out", () => {
  assert.deepEqual(chooseRows(table, "all"), [10, 11, 12]);
  assert.deepEqual(chooseRows(table, "all", [11]), [10, 12]);
  assert.deepEqual(chooseRows(table, "yes:1"), [10]);
  assert.deepEqual(chooseRows(table, "weak:1"), [12]);
  assert.deepEqual(chooseRows(table, "tag:EU"), [10]);
  assert.deepEqual(chooseRows(table, "tag:a:b"), [11]);
});

test("only a list of people with emails can be a recipient", () => {
  assert.deepEqual(
    contactColumns(table).map((c) => c.name),
    ["contacts"],
  );
});

test("groups left out rows, the most common reason first", () => {
  const skipped = ["b", "a", "a"].map((reason, row_id) => ({ row_id, reason }));
  assert.deepEqual(
    byReason(skipped).map(([reason, rows]) => [reason, rows.length]),
    [
      ["a", 2],
      ["b", 1],
    ],
  );
});

test("says how long a batch takes", () => {
  assert.equal(pace(1, 40), "about a minute");
  assert.equal(pace(40, 40), "about 40 minutes");
  assert.equal(pace(41, 40), "about 2 days");
  assert.equal(pace(41, 80, 2), "about 21 minutes");
});

test("an alert choice survives saving and loading", () => {
  for (const [kind, text] of [
    ["any", ""],
    ["yes", ""],
    ["no", ""],
    ["above", "200"],
    ["below", "-1.5"],
    ["formula", "new in ['a', 'b']"],
  ])
    assert.deepEqual(readRule(alertRule(kind, text)), { kind, text });
});

test("names a better version only when chance is an unlikely reason", () => {
  const v = (sent, replied, waiting = 0) => ({ sent, replied, waiting });
  const early = "Too early to say which one works better.";
  assert.equal(compare([v(0, 0), v(0, 0)]), early);
  assert.equal(compare([v(10, 4), v(10, 0)]), early);
  assert.match(compare([v(200, 30), v(200, 10)]), /^Version A gets more/);
  assert.match(compare([v(200, 10), v(200, 30)]), /^Version B gets more/);
  assert.match(compare([v(200, 20), v(200, 22)]), /^No clear winner/);
  assert.equal(compare([v(200, 20, 50), v(200, 22, 50)]), early);
  assert.equal(portion(3, 25), "12%");
  assert.equal(portion(0, 0), "");
});
