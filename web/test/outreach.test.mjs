import assert from "node:assert/strict";
import test from "node:test";
import {
  alertRule,
  byReason,
  chooseRows,
  compare,
  contactColumns,
  outdatedEmails,
  outdatedNotice,
  pace,
  portion,
  previewOf,
  readRule,
  sameAddress,
  weakEmails,
  weakNotice,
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

test("several people are left out at once, each with every row they have", () => {
  const rows = [
    ["Ann@bücher.example"],
    ["ann@xn--bcher-kva.example"],
    ["bob@a.org"],
    [" Bob@A.org "],
    ["cy@a.org"],
    [],
  ].map(([email], id) => ({
    id,
    inputs: { mail: email },
    values: { 2: email ? [{ email }, { email: "cy@a.org" }] : [] },
  }));
  const shown = [
    { row_id: 1, to: "ann@xn--bcher-kva.example" },
    { row_id: 2, to: "bob@a.org" },
  ];
  for (const to of ["field:mail", "column:2"])
    assert.deepEqual(sameAddress({ rows }, to, ...shown), [0, 1, 2, 3]);
  assert.deepEqual(sameAddress({ rows }, "field:mail"), []);
});

test("many people are left out in one pass over the rows", () => {
  let reads = 0;
  const rows = Array.from({ length: 2000 }, (_, id) => ({
    id,
    inputs: {
      get mail() {
        reads++;
        return `p${id % 1000}@a.org`;
      },
    },
  }));
  const shown = rows
    .slice(0, 500)
    .map(({ id }) => ({ row_id: id, to: `p${id}@a.org` }));
  assert.equal(sameAddress({ rows }, "field:mail", ...shown).length, 1000);
  assert.ok(reads <= rows.length, `${reads} reads`);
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
    { row_id: 10, to: "ann@a.org", outdated: [] },
    { row_id: 11, to: "bob@a.org", outdated: ["size"] },
    { row_id: 12, to: "cy@a.org", outdated: [] },
  ];
  // The server names what the message uses.
  for (const choice of ["all", "tag:1"])
    assert.deepEqual(outdatedEmails(old, choice, emails), [
      { row_id: 11, to: "bob@a.org", names: ["size"] },
    ]);
  // The answer that chose the rows counts as well, once.
  for (const choice of ["yes:1", "weak:1"])
    assert.deepEqual(outdatedEmails(old, choice, emails), [
      { row_id: 10, to: "ann@a.org", names: ["fit"] },
      { row_id: 11, to: "bob@a.org", names: ["size", "fit"] },
    ]);
  assert.deepEqual(outdatedEmails(old, "yes:2", [emails[1]]), [
    { row_id: 11, to: "bob@a.org", names: ["size"] },
  ]);
});

test("people with outdated answers are left out with every row they have", () => {
  const rows = ["ann@a.org", "bob@a.org", "Ann@a.org", ""].map((mail, id) => ({
    id,
    inputs: { mail },
    outdated: id ? [] : [1],
  }));
  const people = { columns: [{ id: 1, name: "size" }], rows };
  const emails = [
    { row_id: 0, to: "ann@a.org", outdated: ["size"] },
    { row_id: 1, to: "bob@a.org", outdated: [] },
  ];
  const old = outdatedEmails(people, "all", emails);
  assert.deepEqual(sameAddress(people, "field:mail", ...old), [0, 2]);
});

test("the notice about outdated answers fits one and many", () => {
  const notice = (count, ...names) =>
    outdatedNotice(
      names.map((names, row_id) => ({ row_id, names })),
      count,
    );
  assert.equal(
    notice(3, ["CEO"]),
    "1 of these 3 emails uses answers that are out of date (CEO). Update them in the table first, or leave that person out.",
  );
  assert.equal(
    notice(3, ["CEO"], ["CEO", "Size"]),
    "2 of these 3 emails use answers that are out of date (CEO, Size). Update them in the table first, or leave those people out.",
  );
  assert.equal(
    notice(1, ["CEO"]),
    "This email uses answers that are out of date (CEO). Update them in the table first, or leave that person out.",
  );
});

test("names the answers with weak proof that an email uses", () => {
  const emails = [
    { row_id: 10, outdated: [], weak: [] },
    { row_id: 11, outdated: ["size"], weak: ["CEO", "size"] },
    { row_id: 12, outdated: [], weak: ["CEO"] },
  ];
  const [both, one] = [emails[1], emails[2]];
  assert.deepEqual(weakEmails(emails), [both, one]);
  assert.deepEqual(weakEmails([emails[0]]), []);
  assert.deepEqual(weakEmails([]), []);
  // An email can be out of date as well. Each list has its own names.
  const [old] = outdatedEmails({ columns: [], rows: [] }, "all", emails);
  assert.deepEqual(old.names, ["size"]);
});

test("the notice about weak proof fits one and many", () => {
  const notice = (count, ...names) =>
    weakNotice(
      names.map((weak, row_id) => ({ row_id, weak })),
      count,
    );
  assert.equal(
    notice(3, ["CEO"]),
    "1 of these 3 emails uses an answer with weak proof (CEO). Check it in the table first, or leave that person out.",
  );
  assert.equal(
    notice(3, ["CEO", "Size"]),
    "1 of these 3 emails uses answers with weak proof (CEO, Size). Check them in the table first, or leave that person out.",
  );
  assert.equal(
    notice(3, ["CEO"], ["CEO", "Size"]),
    "2 of these 3 emails use answers with weak proof (CEO, Size). Check them in the table first, or leave those people out.",
  );
  assert.equal(
    notice(2, ["CEO"], ["CEO"]),
    "2 of these 2 emails use answers with weak proof (CEO). Check them in the table first, or leave those people out.",
  );
  assert.equal(
    notice(1, ["CEO"]),
    "This email uses an answer with weak proof (CEO). Check it in the table first, or leave that person out.",
  );
  assert.equal(
    notice(1, ["CEO", "Size"]),
    "This email uses answers with weak proof (CEO, Size). Check them in the table first, or leave that person out.",
  );
});
