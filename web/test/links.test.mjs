import assert from "node:assert/strict";
import test from "node:test";
import {
  CHECKS,
  condition,
  example,
  itemParts,
  lookup,
  readCondition,
  receiving,
  sending,
  sent,
} from "../app/lib/links.js";

test("fields without a name are not received, and the key always is", () => {
  assert.deepEqual(
    receiving({ domain: " site ", staff: "", city: "city" }, "domain"),
    { site: "domain", city: "city" },
  );
  assert.throws(() => receiving({ domain: " " }, "domain"), /tells rows apart/);
  assert.throws(
    () => receiving({ domain: "a", city: "a " }, "domain"),
    /arrive as “a”/,
  );
});

test("the example can be pasted into a shell, also with a quote in a name", () => {
  const text = example("https://app.example.org", "/incoming/4", "oci_x", {
    "firm's site": "domain",
  });
  assert.match(
    text,
    /^curl -X POST https:\/\/app\.example\.org\/api\/incoming\/4 \\\n/,
  );
  assert.match(text, /Bearer oci_x/);
  assert.ok(text.endsWith(`-d '{"firm'\\''s site":"Your domain"}'`));
});

test("a list shows the parts that hold one value", () => {
  const rows = [
    { values: { 5: [{ name: "Ada", links: ["x"], email: null }] } },
    { values: { 5: ["plain", null] } },
    { values: { 5: null } },
    { values: {} },
  ];
  assert.deepEqual(itemParts(rows, 5), ["name", "email", "$"]);
});

test("a list goes to a new or an existing table", () => {
  const form = {
    columnId: 5,
    name: " People ",
    items: { email: "email", title: "" },
    parents: { domain: "company" },
    key: "email",
    match: "text",
  };
  assert.deepEqual(sending(form), {
    column_id: 5,
    item_fields: { email: "email" },
    parent_fields: { domain: "company" },
    new_table_name: "People",
    row_key_field: "email",
    key_type: "text",
  });
  assert.deepEqual(sending({ ...form, target: 9 }), {
    column_id: 5,
    item_fields: { email: "email" },
    parent_fields: { domain: "company" },
    target_table_id: 9,
  });
  assert.throws(() => sending({ ...form, key: "" }), /tells the rows apart/);
  assert.throws(() => sending({ ...form, items: {} }), /at least one part/);
  assert.throws(
    () => sending({ ...form, parents: { domain: "email" } }),
    /Two values go to “email”/,
  );
});

test("says how many rows arrived", () => {
  assert.equal(
    sent({ inserted: 1200, duplicates: 1, invalid: 0 }),
    "1,200 rows added. 1 was there already.",
  );
  assert.match(
    sent({ inserted: 0, duplicates: 0, invalid: 2 }),
    /2 were left out/,
  );
});

test("a lookup asks for a value only when it copies one", () => {
  const form = {
    name: "Employer size",
    local: "company",
    source: 4,
    match: "domain",
    mode: "first",
    value: "employees",
  };
  assert.deepEqual(lookup(form), {
    name: "Employer_size",
    local_field: "company",
    source_table_id: 4,
    match_field: "domain",
    mode: "first",
    value_field: "employees",
  });
  assert.ok(!("value_field" in lookup({ ...form, mode: "count" })));
  assert.throws(() => lookup({ ...form, name: "12" }), /letter/);
});

test("every condition the form can make can be opened again", () => {
  const values = { text: 'say "hi"', number: "1,500" };
  for (const [check, , kind] of CHECKS) {
    const formula = condition({ field: "a b", check, value: values[kind] });
    const { value, ...rest } = readCondition(formula);
    assert.deepEqual(rest, { field: "a b", check });
    assert.equal(value, { text: 'say "hi"', number: "1500" }[kind] ?? "");
  }
  assert.equal(readCondition('{{a}} != "" and {{b}} > 2'), undefined);
  assert.equal(readCondition("LEN({{a}}) > 2"), undefined);
  assert.throws(
    () => condition({ field: "a", check: "above", value: "many" }),
    /number/,
  );
  assert.throws(
    () => condition({ field: "a", check: "is", value: "{{b}}" }),
    /brackets/,
  );
});
