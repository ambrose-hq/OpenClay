import assert from "node:assert/strict";
import test from "node:test";
import {
  MOST_FILTERS,
  NONE,
  address,
  arrange,
  describe,
  describeSort,
  download,
  isActive,
  isPlain,
  nextSort,
  numbersIn,
  pick,
  plainly,
  rulesFor,
  same,
  skipped,
  targets,
  toFilter,
} from "../app/lib/filters.js";

const values = [
  "430",
  "0",
  "1",
  "8",
  "50",
  "100",
  "1,200",
  "51-200",
  "",
  " 7 ",
];
const table = {
  fields: ["domain", "count"],
  columns: [
    { id: 1, name: "employees", value_type: "number" },
    { id: 2, name: "fit", value_type: "bool" },
    { id: 3, name: "about", value_type: "string", hidden: true },
    { id: 4, name: "founded", value_type: "date" },
    { id: 5, name: "people", value_type: "list" },
  ],
  rows: values.map((count, i) => ({
    id: i + 1,
    inputs: { domain: `c${i}.example`, count },
  })),
};
const target = (name) => targets(table).find((t) => t.name === name);
const rules = (name) => rulesFor(target(name), table.rows);
const rule = (name, label) => rules(name).find((r) => r.label === label);

test("a plain number is what the server can read as one", () => {
  for (const v of ["430", "0", " 7 ", "-5", "+5", "1.", ".5", "1.25", 12])
    assert.equal(isPlain(v), true, String(v));
  for (const v of ["", " ", ".", "1,200", "51-200", "1e5", "\t7", "٣", null])
    assert.equal(isPlain(v), false, String(v));
});

test("counts the numbers in an imported field", () => {
  assert.deepEqual(numbersIn(table.rows, "count"), {
    numbers: 7,
    others: 2,
    example: "1,200",
  });
  assert.equal(numbersIn(table.rows, "domain").numbers, 0);
  assert.equal(
    skipped(numbersIn(table.rows, "count")),
    "2 values, such as 1,200, are not plain numbers. Number filters skip them, and sorting puts them last.",
  );
  assert.equal(
    skipped({ numbers: 4, others: 1, example: "n/a" }),
    "1 value, n/a, is not a plain number. Number filters skip it, and sorting puts it last.",
  );
  // With fewer numbers than text, the field sorts from A to Z.
  assert.equal(
    skipped({ numbers: 1, others: 2, example: "Acme" }),
    "2 values, such as Acme, are not plain numbers. Number filters skip them.",
  );
  assert.match(
    skipped({ numbers: 1, others: 1, example: "a" }),
    /, and sorting puts it last\.$/,
  );
  assert.equal(skipped({ numbers: 4, others: 0 }), "");
  assert.equal(skipped({ numbers: 0, others: 4, example: "a" }), "");
});

test("offers hidden columns too, and says that they are hidden", () => {
  assert.deepEqual(
    targets(table).map((t) => t.label),
    [
      "domain",
      "count",
      "employees",
      "fit",
      "about (hidden)",
      "founded",
      "people",
    ],
  );
  const twins = targets({
    fields: ["a", "column 1"],
    columns: [{ id: 1, name: "a", value_type: "string" }],
  });
  assert.equal(new Set(twins.map((t) => t.key)).size, 3);
});

test("offers the rules that fit each kind of value", () => {
  const labels = (name) => rules(name).map((r) => r.label);
  const empty = ["is empty", "is not empty"];
  const states = [
    "failed on its last try",
    "has weak proof",
    "is not empty and has no weak proof",
  ];
  const number = ["is", "is not", "is … or more", "is … or less"].concat([
    "is over",
    "is under",
  ]);
  assert.deepEqual(labels("employees"), [...number, ...empty, ...states]);
  assert.deepEqual(labels("fit"), ["is yes", "is no", "is empty", ...states]);
  assert.deepEqual(labels("about"), [
    "is",
    "is not",
    "contains",
    ...empty,
    ...states,
  ]);
  assert.deepEqual(labels("founded"), [
    "is on or after",
    "is on or before",
    ...empty,
    ...states,
  ]);
  assert.deepEqual(labels("people"), [...empty, ...states]);
  assert.deepEqual(labels("domain"), ["is", "is not", "contains", ...empty]);
  // Some numbers and some text, so both can be found.
  assert.deepEqual(labels("count"), [...number, "contains", ...empty]);
  const whole = table.rows.filter((r) => isPlain(r.inputs.count));
  assert.deepEqual(
    rulesFor(target("count"), whole).map((r) => r.label),
    [...number, ...empty],
  );
});

test("says what the rule for is not leaves out", () => {
  assert.equal(rule("domain", "is not").note, "Empty cells are left out.");
  assert.match(rule("employees", "is not").note, /not plain numbers/);
  assert.match(rule("count", "is not").note, /^Empty cells .* With a number/);
});

test("never says proven, because most answers were never checked", () => {
  for (const { name } of targets(table))
    for (const r of rules(name))
      assert.doesNotMatch(r.label + (r.note || ""), /prove/i);
});

test("sends numbers as numbers and a verdict as true or false", () => {
  const sent = (name, label, typed) =>
    toFilter(target(name), rule(name, label), typed);
  assert.deepEqual(sent("employees", "is … or more", "50"), {
    column_id: 1,
    op: "gte",
    value: 50,
  });
  assert.deepEqual(sent("count", "is", "0"), {
    field: "count",
    op: "eq",
    value: 0,
  });
  assert.equal(sent("count", "is", " 51-200 ").value, "51-200");
  assert.equal(sent("domain", "is", "50").value, "50");
  assert.equal(sent("domain", "contains", " .org ").value, ".org");
  assert.equal(sent("fit", "is no").value, false);
  assert.equal(sent("employees", "is over", "5").op, "gt");
  assert.equal(sent("employees", "is under", "5").op, "lt");
  assert.equal(sent("employees", "is … or less", "5").op, "lte");
  assert.equal(sent("founded", "is on or before", "2026-01-31").op, "lte");
  assert.equal(sent("founded", "is on or after", "2026-01-31").op, "gte");
  assert.deepEqual(sent("people", "is empty", "left over"), {
    column_id: 5,
    op: "blank",
  });
  for (const [name, label, typed] of [
    ["employees", "is", ""],
    ["employees", "is", "many"],
    ["employees", "is", "1e999"],
    ["domain", "contains", "  "],
    ["domain", "contains", "a".repeat(2001)],
  ])
    assert.equal(sent(name, label, typed), undefined, typed.slice(0, 9));
});

test("says a filter in words", () => {
  const say = (filter) => describe(filter, table);
  assert.equal(
    say({ column_id: 1, op: "gte", value: 200 }),
    "employees is 200 or more",
  );
  assert.equal(
    say({ field: "domain", op: "contains", value: ".org" }),
    "domain contains “.org”",
  );
  assert.equal(say({ column_id: 2, op: "eq", value: true }), "fit is yes");
  assert.equal(
    say({ column_id: 4, op: "gte", value: "2026-01-31" }),
    "founded is on or after 2026-01-31",
  );
  assert.equal(
    say({ column_id: 4, op: "lte", value: "2026-01-31" }),
    "founded is on or before 2026-01-31",
  );
  assert.equal(
    say({ column_id: 3, field: null, op: "in", value: ["a", 5] }),
    "about (hidden) is a or 5",
  );
  assert.equal(
    say({ column_id: 1, op: "proven", value: null }),
    "employees is not empty and has no weak proof",
  );
  assert.equal(say({ column_id: 1, op: "weak" }), "employees has weak proof");
  assert.equal(
    say({ column_id: 1, op: "failed" }),
    "employees failed on its last try",
  );
  assert.equal(say({ column_id: 9, op: "blank" }), "a deleted column is empty");
  // A rule that a newer server may add must not break the page.
  assert.equal(say({ column_id: 1, op: "near", value: 5 }), "employees near 5");
});

test("a click on a heading sorts up, then down, then not at all", () => {
  const up = nextSort([], target("employees"), table.rows);
  assert.deepEqual(up, [{ column_id: 1, direction: "asc" }]);
  const down = nextSort(up, target("employees"), table.rows);
  assert.deepEqual(down, [{ column_id: 1, direction: "desc" }]);
  assert.deepEqual(nextSort(down, target("employees"), table.rows), []);
  assert.deepEqual(nextSort(down, target("domain"), table.rows), [
    { field: "domain", direction: "asc" },
  ]);
  // A field needs to be told that it holds numbers. A column does not.
  assert.deepEqual(nextSort([], target("count"), table.rows), [
    { field: "count", direction: "asc", numeric: true },
  ]);
  // A saved view can sort by several. A click then starts again.
  const several = [
    { column_id: 1, field: null, direction: "asc", numeric: false },
    { column_id: 2, field: null, direction: "asc", numeric: false },
  ];
  assert.deepEqual(nextSort(several, target("employees"), table.rows), up);
  assert.deepEqual(
    nextSort(several.slice(0, 1), target("employees"), table.rows),
    down,
  );
});

test("sorts a field as numbers only when at least half of it is numbers", () => {
  const click = (...values) =>
    nextSort(
      [],
      { field: "company" },
      values.map((company, i) => ({ id: i, inputs: { company } })),
    )[0];
  // One company called 1010 must not stop the names from sorting A to Z.
  assert.deepEqual(click("Acme", "1010", "Zed"), {
    field: "company",
    direction: "asc",
  });
  assert.equal(click("5", "6", "1,200").numeric, true);
  assert.equal(click("5", "many").numeric, true);
  assert.equal(click("5", "many", "", " ", null).numeric, true);
  assert.equal("numeric" in click("", null), false);
});

test("says the order in words", () => {
  const by = (...sort) => describeSort(sort, table);
  assert.equal(
    by({ column_id: 1, direction: "desc" }),
    "employees (largest first)",
  );
  assert.equal(
    by(
      { column_id: 2, direction: "desc" },
      { field: "domain", direction: "asc" },
      { field: "count", direction: "asc", numeric: true },
      { column_id: 4, direction: "desc" },
    ),
    "fit (yes first), then domain (A first), then count (smallest first), then founded (latest first)",
  );
});

test("knows when a view was changed", () => {
  const saved = {
    filters: [{ field: null, column_id: 2, op: "eq", value: false }],
    sort: [
      { field: "count", column_id: null, direction: "asc", numeric: false },
    ],
  };
  const now = {
    filters: [{ column_id: 2, op: "eq", value: false }],
    sort: [{ direction: "asc", field: "count" }],
  };
  assert.equal(same(saved, now), true);
  assert.equal(
    same(saved, { ...now, filters: [{ column_id: 2, op: "blank" }] }),
    false,
  );
  assert.equal(
    same(saved, { ...now, sort: [{ ...now.sort[0], numeric: true }] }),
    false,
  );
  assert.equal(same(saved, { ...now, sort: [] }), false);
  assert.equal(isActive(NONE), false);
  assert.equal(isActive(now), true);
});

test("asks for a saved view by id until it is changed", () => {
  const query = { filters: [{ field: "a&b", op: "eq", value: "é" }], sort: [] };
  const view = { id: 7, name: "Mine", query };
  assert.equal(address(3, query, view), "/tables/3?view_id=7");
  const changed = { ...query, sort: [{ field: "a&b", direction: "asc" }] };
  for (const path of [address(3, changed, view), address(3, changed, null)]) {
    const [start, text] = path.split("?query=");
    assert.equal(start, "/tables/3");
    assert.deepEqual(JSON.parse(decodeURIComponent(text)), changed);
  }
  // The web server refuses a long address before the API can explain it.
  const long = {
    filters: [{ field: "a", op: "eq", value: "é".repeat(2000) }],
    sort: [],
  };
  const both = { ...long, filters: [long.filters[0], long.filters[0]] };
  assert.throws(() => address(3, both, null), /too long/);
  // It passed 15,873 characters and refused 16,413, with room for a cookie.
  const near = { ...long, filters: [{ ...long.filters[0], value: "a" }] };
  for (const [size, fits] of [
    [11000, true],
    [12500, false],
  ]) {
    near.filters[0].value = "a".repeat(size);
    if (fits) assert.ok(address(3, near, null).length > size);
    else assert.throws(() => address(3, near, null), /too long/);
  }
  assert.equal(address(3, both, { id: 7, query: both }), "/tables/3?view_id=7");
});

test("downloads what the page shows, not what a view may become", () => {
  const query = { filters: [{ field: "a", op: "eq", value: "é" }], sort: [] };
  const view = { id: 7, name: "Mine", query };
  const [start, text] = download(3, query, view).split("?query=");
  assert.equal(start, "/tables/3/export");
  assert.deepEqual(JSON.parse(decodeURIComponent(text)), query);
  // Only the saved view itself is short enough then.
  const filter = { field: "a", op: "eq", value: "é".repeat(2000) };
  const long = { filters: [filter, filter], sort: [] };
  assert.equal(
    download(3, long, { id: 7, query: long }),
    "/tables/3/export?view_id=7",
  );
  assert.throws(() => download(3, long, view), /too long/);
});

test("shows the matching rows of the full table, in the server's order", () => {
  const picked = pick(table.rows, [3, 1, 99]);
  assert.deepEqual(
    picked.map((r) => r.id),
    [3, 1],
  );
  assert.equal(picked[0], table.rows[2]);
});

test("reads the rows it may show without a second filter in the browser", () => {
  const query = { filters: [{ column_id: 1, op: "filled" }], sort: [] };
  const all = { rows: table.rows, narrowed: false };
  assert.deepEqual(arrange(table.rows, NONE, { query, ids: [1] }), all);
  assert.deepEqual(arrange(table.rows, query, null), all);
  assert.deepEqual(arrange(table.rows, query, { query, problem: "x" }), all);
  assert.deepEqual(arrange(table.rows, query, { query, ids: [2] }), {
    rows: [table.rows[1]],
    narrowed: true,
  });
  const sort = { filters: [], sort: [{ field: "count", direction: "asc" }] };
  assert.equal(
    arrange(table.rows, sort, { query: sort, ids: [2, 1] }).narrowed,
    false,
  );
});

test("says why the server refused in plain words", () => {
  assert.equal(
    plainly("View name in use"),
    "Another view of this table already has that name. Choose a different one.",
  );
  assert.match(plainly("Request failed (431)"), /too long/);
  assert.match(plainly("Request failed (414)"), /too long/);
  assert.match(
    plainly("String should have at most 12000 characters"),
    /too long/,
  );
  assert.match(plainly("Unknown column"), /deleted/);
  assert.match(plainly("Unknown input field"), /deleted/);
  // The server takes no more than this (api/views.py).
  assert.equal(MOST_FILTERS, 12);
  for (const text of ["Request failed (500)", "Failed to fetch"])
    assert.match(plainly(text), /Try again\.$/);
  assert.equal(
    plainly("Request failed (500)"),
    "Something went wrong on the server. Try again.",
  );
  // Chrome, Firefox and Safari each say it their own way.
  for (const text of [
    "Failed to fetch",
    "NetworkError when attempting to fetch resource.",
    "Load failed",
  ])
    assert.equal(plainly(text), "The server could not be reached. Try again.");
  assert.equal(plainly("Something else"), "Something else");
});
