import assert from "node:assert/strict";
import test from "node:test";
import {
  alertRule,
  byReason,
  chooseRows,
  compare,
  contactColumns,
  outdatedEmails,
  pace,
  portion,
  previewOf,
  readRule,
  sameAddress,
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

test("a person left out stays out when another row has their address", () => {
  const people = {
    ...table,
    rows: [
      { id: 1, inputs: { mail: "Ann@a.org" }, values: { 2: [] } },
      { id: 2, inputs: { mail: " ann@a.org " }, values: {} },
      { id: 3, inputs: {}, values: { 2: [{ email: "ann@a.org" }] } },
    ],
  };
  const ann = { row_id: 1, to: "ann@a.org" };
  assert.deepEqual(sameAddress(people, "field:mail", ann), [1, 2]);
  assert.deepEqual(sameAddress(people, "column:2", { ...ann, row_id: 3 }), [3]);
  // The row that was shown is always one of them.
  assert.deepEqual(sameAddress(people, "field:other", ann), [1]);
});

test("the server is never asked for a preview of nobody", async () => {
  const sent = [];
  const send = async (path, body) => (sent.push(body), { emails: [1] });
  assert.deepEqual(await previewOf(send, "/p", { row_ids: [] }), {
    emails: [],
    skipped: [],
  });
  assert.deepEqual(sent, []);
  assert.deepEqual(await previewOf(send, "/p", { row_ids: [4] }), {
    emails: [1],
  });
  assert.deepEqual(sent, [{ row_ids: [4] }]);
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

test("one address with an accent is found in both ways to write it", () => {
  const people = {
    rows: [
      { id: 1, inputs: { mail: "Ann@bücher.example" } },
      { id: 2, inputs: { mail: "ann@xn--bcher-kva.example" } },
      { id: 3, inputs: { mail: "bob@bücher.example" } },
      { id: 4, inputs: { mail: "not an address" } },
    ],
  };
  const shown = { row_id: 2, to: "ann@xn--bcher-kva.example" };
  assert.deepEqual(sameAddress(people, "field:mail", shown), [1, 2]);
});

test("names the outdated answers that an email rests on", () => {
  const old = {
    columns: [
      { id: 1, name: "fit" },
      { id: 2, name: "size" },
    ],
    rows: [
      { id: 10, outdated: [1] },
      { id: 11, outdated: [1, 2] },
      { id: 12, outdated: [2] },
    ],
  };
  const emails = [
    { row_id: 10, outdated: [] },
    { row_id: 11, outdated: ["size"] },
    { row_id: 12, outdated: [] },
  ];
  // The server names what the message uses.
  for (const choice of ["all", "tag:1"])
    assert.deepEqual(outdatedEmails(old, choice, emails), [
      { row_id: 11, names: ["size"] },
    ]);
  // The answer that chose the rows counts as well, once.
  for (const choice of ["yes:1", "weak:1"])
    assert.deepEqual(outdatedEmails(old, choice, emails), [
      { row_id: 10, names: ["fit"] },
      { row_id: 11, names: ["size", "fit"] },
    ]);
  assert.deepEqual(outdatedEmails(old, "yes:2", [emails[1]]), [
    { row_id: 11, names: ["size"] },
  ]);
});
