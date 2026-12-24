import assert from "node:assert/strict";
import test from "node:test";
import { headline, ideas, notes, reading } from "../app/lib/ask.js";

const plan = (p) => ({ answer: "count", filters: [], sort: [], ...p });
const answer = (a) => ({
  gaps: [],
  partial: [],
  weak: 0,
  read: 0,
  value: null,
  matched: 0,
  total: 60,
  rows: [],
  ...a,
  plan: plan(a.plan),
});

test("says how a question was read", () => {
  assert.equal(reading(plan({})), "every row");
  assert.equal(
    reading(
      plan({
        filters: [
          { column: "country", op: "in", value: ["UK", "United Kingdom"] },
          { column: "staff", op: "gt", value: 1000 },
          { column: "fit", op: "eq", value: true },
        ],
        by: "industry",
        sort: [{ column: "staff", direction: "desc" }],
      }),
    ),
    "country is UK or United Kingdom, and staff is over 1000, and fit is yes, split by industry, sorted by staff, highest first",
  );
});

test("gives the figure and what it is", () => {
  assert.deepEqual(headline(answer({ matched: 15 })), {
    figure: "15",
    label: "of 60 rows, 25%",
  });
  assert.equal(headline(answer({ matched: 60 })).label, "rows in this table");
  assert.equal(
    headline(answer({ matched: 1, total: 70000 })).label,
    "of 70,000 rows, under 0.1%",
  );
  assert.equal(headline(answer({ total: 0 })).figure, "0");
  const list = { answer: "list" };
  assert.deepEqual(
    headline(answer({ plan: list, matched: 60, rows: Array(10) })),
    { label: "First 10 of 60 rows" },
  );
  const average = { answer: "average", column: "staff" };
  assert.deepEqual(
    headline(answer({ plan: average, matched: 1, value: 1234.567 })),
    { figure: "1,234.57", label: "Average staff of 1 row" },
  );
  assert.equal(
    headline(answer({ plan: average, matched: 4 })).label,
    "No numbers in staff to work with",
  );
});

test("warns about whatever could be missing", () => {
  const gaps = [{ column: "staff", rows: 1 }];
  assert.deepEqual(notes(answer({ gaps })), [
    "1 row has no usable staff, so the answer may miss it.",
  ]);
  const blank = { filters: [{ column: "staff", op: "blank" }] };
  assert.deepEqual(notes(answer({ gaps, plan: blank })), []);
  assert.deepEqual(notes(answer({ gaps, plan: { by: "staff" } })), []);
  assert.equal(
    notes(answer({ partial: ["city"], weak: 2, read: 40, matched: 50 })).length,
    3,
  );
});

test("suggests questions about the table's own columns", () => {
  const columns = [
    { name: "staff", value_type: "number" },
    { name: "fit", value_type: "bool" },
    { name: "secret", value_type: "string", hidden: true },
  ];
  assert.deepEqual(ideas({ columns, fields: ["domain"] }), [
    "Which 10 have the highest staff?",
    "What is the average staff?",
    "How many are fit?",
  ]);
  assert.deepEqual(ideas({ columns: [], fields: ["domain"] }), [
    "Which ones have no domain?",
  ]);
});
