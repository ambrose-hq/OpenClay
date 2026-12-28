import assert from "node:assert/strict";
import { test } from "node:test";
import { explain } from "../app/lib/errors.js";

const PATTERN = "String should match pattern '^[a-zA-Z][a-zA-Z0-9_]{0,62}$'";
const REFERENCE = "Reference existing fact columns by name";
const COMPARE = "Use comparisons, lists, and, or and not";
const HELP =
  "This formula could not be read. Write it like employees >= 200. You can use >=, <=, >, <, ==, and, or, not.";
const COMMAS = " Write numbers without commas.";

const table = {
  fields: ["company", "domain", "count"],
  columns: [{ name: "employees" }, { name: "industry" }, { name: "fit" }],
};
const formula = (text, name = "big") =>
  explain(REFERENCE, table, { name, formula: text });
const judgement = (...depends_on) =>
  explain(REFERENCE, table, { name: "big", prompt: "Good?", depends_on });

test("explains a column name that is not allowed and suggests one", () => {
  const name = (name) => explain(PATTERN, table, { name });
  const rule =
    "Use only letters, numbers and _ in the column name, starting with a letter.";
  assert.equal(name("Good fit"), rule + " Try “Good_fit”.");
  assert.equal(name(" 2024 plan-B "), rule + " Try “plan_B”.");
  assert.equal(name("Résumé"), rule + " Try “Resume”.");
  assert.equal(name("a - b"), rule + " Try “a_b”.");
  assert.equal(
    name("a ".repeat(70)),
    rule + " Try “" + "a_".repeat(31) + "a”.",
  );
  // Nothing useful to suggest, or the suggestion is taken.
  assert.equal(name("2024"), rule);
  assert.equal(name(" employees"), rule);
  assert.equal(name("count!"), rule);
  assert.equal(name("and!"), rule);
  assert.equal(
    name("a".repeat(64)),
    "Use 63 characters or fewer in the column name.",
  );
});

test("names the wrong entry in the fact columns box", () => {
  const entries = (...depends_on) =>
    explain(PATTERN, table, { name: "big", depends_on });
  assert.equal(
    entries("employees", "head count"),
    "“head count” in “Fact columns” is not a column name. Enter names of columns in this table, separated by commas.",
  );
  assert.equal(
    entries("employees", ""),
    "“Fact columns” has an empty entry. Enter names of columns in this table, separated by commas.",
  );
  // A 63-letter name is allowed, so only the entry is wrong.
  assert.match(
    explain(PATTERN, table, { name: "a".repeat(63), depends_on: ["a b"] }),
    /^“a b” in/,
  );
  // Both boxes are wrong: the name comes first on the form.
  assert.match(
    explain(PATTERN + ", " + PATTERN, table, {
      name: "Good fit",
      depends_on: ["head count"],
    }),
    /Try “Good_fit”/,
  );
});

test("suggests the column when only the capitals differ", () => {
  assert.equal(formula("Employees >= 200"), "Did you mean “employees”?");
  assert.equal(judgement("Industry"), "Did you mean “industry”?");
});

test("explains that a formula cannot read an imported field", () => {
  const help =
    "“count” is an imported field, and formulas can only read columns. Add a Research column that uses it, then use that column's name here.";
  assert.equal(formula("count >= 200"), help);
  assert.equal(formula("employees > 5 and Count >= 200"), help);
  assert.equal(
    judgement("count"),
    "“count” is an imported field, and only columns can be used here. Add a Research column that uses it, then use that column's name here.",
  );
});

test("explains that a formula cannot use its own column", () => {
  const help =
    "“fit” is this column's own name, and a formula cannot use its own column.";
  assert.equal(formula("fit == True", "fit"), help);
  assert.equal(formula("Fit == True", "fit"), help);
  // The new column was given the name of the column it reads.
  assert.equal(
    formula("employees >= 200", "employees"),
    help.replace("fit", "employees"),
  );
  assert.equal(
    judgement("big"),
    "“big” is this column's own name, and a column cannot use itself.",
  );
});

test("explains a name that is no column", () => {
  assert.equal(
    formula("industry == software"),
    "There is no column called “software”. If it is text, put it in quotes.",
  );
  assert.equal(judgement("nope"), "There is no column called “nope”.");
});

test("never blames quoted text, numbers, comments or the formula's own words", () => {
  for (const known of [
    'industry == "software" and ',
    "industry == 'and nope' or ",
    'industry == "say \\"nope\\"" and ',
    "industry == 'it\\'s nope' and ",
    "employees in [1e5, 0x1F, 1_000, 5.e3] and ",
    "not employees == True and industry != None and employees != False and ",
  ])
    assert.match(formula(known + "wrong > 1"), /called “wrong”/);
  assert.match(formula("größe1 > 1"), /called “größe1”/);
  assert.match(formula("élan > 1"), /called “élan”/);
  assert.equal(formula("employees > 1 # nope"), REFERENCE);
  // Every name is known, so the reason is something else: do not guess.
  assert.equal(formula('industry == "software"'), REFERENCE);
});

test("corrects true, false and none instead of suggesting quotes", () => {
  // Quotes would be accepted, and then match no rows.
  assert.equal(formula("industry == true"), "Write True, not true.");
  assert.equal(formula("industry == FALSE"), "Write False, not FALSE.");
  assert.equal(formula("industry == null"), "Write None, not null.");
  assert.equal(judgement("true"), "There is no column called “true”.");
});

test("says when a formula uses no column", () => {
  assert.equal(
    formula("5 > 3"),
    "This formula needs at least one column. Write it like employees >= 200.",
  );
});

test("shows how to write a formula that could not be read", () => {
  for (const text of ["employees => 200", "employees = 200", "200 employees"])
    assert.equal(explain("Invalid formula", table, { formula: text }), HELP);
  assert.equal(
    explain(COMPARE, table, { formula: "employees + 5 > 10" }),
    HELP,
  );
});

test("asks for straight quotes when a phone typed curly ones", () => {
  for (const text of [
    "industry == “software”",
    "industry == ‘software’",
    "industry in [“software”, “retail”]",
  ])
    assert.equal(
      explain("Invalid formula", table, { formula: text }),
      HELP + ` Use straight quotes, like "this".`,
    );
});

test("mentions commas only when a number has them", () => {
  const read = (text) => explain(COMPARE, table, { formula: text });
  for (const text of [
    "employees >= 1,000",
    "employees >= 12,345,678",
    "(employees >= 1,000)",
    "employees in [1,2] and employees >= 1,000",
  ])
    assert.equal(read(text), HELP + COMMAS);
  // Python cannot read 050, so the server words this one differently.
  assert.equal(
    explain("Invalid formula", table, { formula: "employees >= 1,050" }),
    HELP + COMMAS,
  );
  for (const text of [
    'industry == "1,000" + 5',
    "employees in [100,200] + 5",
    "employees in (100,200)",
    "employees + 5 > 1000",
  ])
    assert.equal(read(text), HELP);
});

test("says what to do about an old preview", () => {
  assert.equal(
    explain("Preview stale or already applied"),
    "This preview is out of date or already applied. Preview the change again.",
  );
});

test("says what to do about a segment with no rows", () => {
  assert.equal(
    explain("Empty selection or missing facts. Refresh first"),
    "No rows match that segment, or some facts are missing. Capital letters matter in segment names.",
  );
});

test("says what to do when a run is already going", () => {
  assert.equal(
    explain("Table already running"),
    "Another run was going on this table, so yours did not start. Try again when it ends.",
  );
});

test("leaves every other message alone", () => {
  for (const message of [
    "Name is already in use",
    "Request failed (500)",
    "String should match pattern '^[0-9]{4}$'",
    "constructor",
  ])
    assert.equal(explain(message, table, { name: "Good fit" }), message);
  // The same message from a form that is not a column form.
  assert.equal(explain(PATTERN, null), PATTERN);
  assert.equal(explain(REFERENCE, table), REFERENCE);
  assert.equal(
    explain("Invalid formula here", table, { formula: "a = b" }),
    "Invalid formula here",
  );
  assert.equal(explain(undefined), undefined);
});
