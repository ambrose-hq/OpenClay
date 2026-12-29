import assert from "node:assert/strict";
import { test } from "node:test";
import {
  checkFile,
  importError,
  keyType,
  nothingAdded,
  problemText,
  readCSV,
  sameFields,
  sheetFormula,
  skippedRows,
  summary,
  unreadable,
} from "../app/lib/imports.js";

test("explains why a row was skipped in plain words", () => {
  assert.equal(
    problemText("missing or oversized key"),
    "The key is blank or too long",
  );
  assert.equal(
    problemText("invalid field count or character"),
    "Wrong number of columns, or an unreadable character",
  );
  assert.equal(problemText("invalid domain"), "Not a valid website address");
  assert.equal(problemText("something new"), "something new");
  assert.equal(problemText("constructor"), "constructor");
});

test("lists rows with problems first, so repeats do not bury them", () => {
  assert.deepEqual(
    skippedRows({
      duplicate_lines: [3, 12],
      invalid_rows: [
        { line: 4, reason: "missing or oversized key" },
        { line: 10, reason: "invalid domain" },
      ],
    }),
    [
      { line: 4, text: "The key is blank or too long" },
      { line: 10, text: "Not a valid website address" },
      { line: 3, text: "Already in this file or table" },
      { line: 12, text: "Already in this file or table" },
    ],
  );
});

test("shows pasted text instead of line numbers", () => {
  assert.deepEqual(
    skippedRows({
      duplicate_lines: [3],
      invalid_rows: [
        { line: 4, reason: "invalid domain" },
        { line: 5, reason: "missing or oversized key" },
      ],
      pasted: ["acme.example", "www.acme.example", "acme", "x".repeat(2000)],
    }),
    [
      { line: 4, typed: "acme", text: "Not a valid website address" },
      {
        line: 5,
        typed: "x".repeat(2000),
        text: "Not a valid website address",
      },
      { line: 3, typed: "www.acme.example", text: "Already in this list" },
    ],
  );
});

test("sums up an import", () => {
  const report = (inserted, repeats, problems) => ({
    inserted,
    duplicate_lines: Array(repeats).fill(2),
    invalid_rows: Array(problems).fill({ line: 2, reason: "" }),
  });
  assert.equal(summary(report(50, 0, 0)), "50 rows added. No rows skipped.");
  assert.equal(
    summary(report(6, 1, 3)),
    "6 rows added. 1 row skipped as a repeat. 3 rows skipped because of a problem.",
  );
  assert.equal(
    summary(report(0, 2000, 0)),
    "0 rows added. 2,000 rows skipped as repeats.",
  );
  assert.equal(
    summary(report(1, 0, 1)),
    "1 row added. 1 row skipped because of a problem.",
  );
});

test("matches a file's fields to a table's in any order", () => {
  assert.equal(sameFields(["company", "domain"], ["domain", "company"]), true);
  assert.equal(sameFields(["company", "domain"], ["domain"]), false);
  assert.equal(sameFields(["company", "domain"], ["domain", "count"]), false);
  assert.equal(sameFields(["company", "domain"], ["domain", "domain"]), false);
  assert.equal(sameFields(undefined, []), false);
});

test("refuses files that cannot work", () => {
  assert.throws(() => checkFile(""), /This file is empty\./);
  assert.throws(() => checkFile("\ufeff \r\n"), /This file is empty\./);
  assert.throws(() => checkFile("", "sheet"), /This sheet is empty\./);
  for (const text of [
    "Company,Domain",
    "Company,Domain\r\n",
    '"Two\nlines",Domain\n\n \n',
  ])
    assert.throws(() => checkFile(text), /This file has headers but no rows\./);
  assert.throws(
    () => checkFile('"Say ""hi""\nthere",Domain\n'),
    /This file has headers but no rows\./,
  );
  assert.throws(
    () => checkFile('"a"b,c\n'),
    /This file has headers but no rows\./,
  );
  assert.throws(
    () => checkFile("\nCompany,Domain\nAcme,acme.example"),
    /The first line of this file is blank\. Put the headers there\./,
  );
  for (const text of [
    "\ufffdPNG\r\n\nnot a csv",
    "Comp\0any,Domain\nAcme,acme.example",
  ])
    assert.throws(
      () => checkFile(text),
      /This does not look like a CSV file\. Save it as CSV UTF-8 and try again\./,
    );
});

test("refuses a file with semicolons that has only headers", () => {
  assert.throws(
    () => checkFile('"Company";"Web\nsite"\r\n'),
    /This file has headers but no rows\./,
  );
});

test("leaves other files to the server", () => {
  checkFile("\ufeffCompany;Revenue;Domain\r\nAcme;1,5;acme.example\r\n");
  checkFile('"Company";"Revenue, EUR";"Web\nsite"\nAcme;1,5;acme.example');
  checkFile("Company\tDomain\nAcme\tacme.example");
  checkFile("Company,Domain\nAcme,acme.example");
  checkFile("Company,Domain\rAcme,acme.example");
  checkFile('"Two\nlines","A ""quoted"" one"\nAcme,acme.example');
  checkFile("Company,Domain\nCaf\ufffd,cafe.example");
});

test("reads CSV the way the server does", () => {
  const read = (text, separator = ",") => [...readCSV(text, separator)];
  assert.deepEqual(read('\ufeffA,B\r\n"1, ""x""\r\ny",2\r3,\n'), [
    ["A", "B"],
    ['1, "x"\r\ny', "2"],
    ["3", ""],
  ]);
  assert.deepEqual(read("A;B\n1,5;2", ";"), [
    ["A", "B"],
    ["1,5", "2"],
  ]);
  assert.deepEqual(read('A\n\n"a"b\nc"d"\n""\n"open\n,'), [
    ["A"],
    [""],
    ["ab"],
    ['c"d"'],
    [""],
    ["open\n,"],
  ]);
  assert.deepEqual(read(""), []);
  // Long values must not run out of stack.
  assert.equal(read(`"${'""x,\n'.repeat(500_000)}"`)[0][0].length, 2_000_000);
});

test("picks the key type from the values", () => {
  const type = (values, key = "Key") =>
    keyType(["Key", "Other"], key, `Key,Other\n${values.join("\n")}\n`);
  assert.equal(type(["acme.example,1", "https://www.b.example/x,2"]), "domain");
  assert.equal(type(["Acme Inc.,a.example", "Two,b.example"]), "text");
  assert.equal(type(["Acme,a.example", "Two,b.example"], "Other"), "domain");
  assert.equal(type(["ann@acme.example,1", "bob@b.example,2"]), "text");
  // As websites these would all be one company.
  const profile = "https://www.linkedin.com/company/";
  assert.equal(type([profile + "acme,1", profile + "two,2"]), "text");
  assert.equal(type(["google.com,1", "x.com,2"]), "domain");
  // Most of the values that are filled in, so blanks do not count.
  assert.equal(
    type([" a.example ,1", ",", "", "b.example", "none,"]),
    "domain",
  );
  assert.equal(type(["a.example,1", "none,2"]), "text");
  assert.equal(type([",1", ",2"]), "text");
  assert.equal(type([]), "text");
});

test("picks the key type with the separator the server used", () => {
  const type = (names, key, text) => keyType(names, key, text);
  assert.equal(
    type(["Size", "Site"], "Site", "\ufeffSize;Site\r\n1,5;a.example\r\n"),
    "domain",
  );
  assert.equal(
    type(["Size", "Site"], "Size", "Size;Site\r\n1,5;a.example\r\n"),
    "text",
  );
  assert.equal(
    type(["Name", "Site"], "Site", "Name\tSite\nA\ta.example\n"),
    "domain",
  );
  assert.equal(
    type(["Site; web"], "Site; web", "Site; web\na.example\n"),
    "domain",
  );
});

test("looks at the first 1,000 rows only", () => {
  const text = (sites) =>
    "Site\n" + "a.example\n".repeat(sites) + "none\n".repeat(5000);
  assert.equal(keyType(["Site"], "Site", text(501)), "domain");
  assert.equal(keyType(["Site"], "Site", text(500)), "text");
});

test("says why an import made no list", () => {
  const none = "No table was made, because no row could be added.";
  assert.equal(
    nothingAdded(
      `${none} 1200 rows: invalid domain (lines 2, 3, 4, 5, 6 and more). 2 rows: missing or oversized key (lines 9, 12). 1 row: invalid field count or character (line 14).`,
    ),
    "No list was made, because no row could be added. Not a valid website address: 1,200 rows (lines 2, 3, 4, 5, 6 and more). The key is blank or too long: 2 rows (lines 9, 12). Wrong number of columns, or an unreadable character: 1 row (line 14). Choose another row key, or set Key type to text.",
  );
  assert.equal(
    nothingAdded(`${none} 1 row: missing or oversized key (line 2).`),
    "No list was made, because no row could be added. The key is blank or too long: 1 row (line 2). Choose another row key.",
  );
  assert.equal(
    nothingAdded(`${none} 1 row: invalid field count or character (line 2).`),
    "No list was made, because no row could be added. Wrong number of columns, or an unreadable character: 1 row (line 2). Fix the file and try again.",
  );
  assert.equal(nothingAdded("Malformed CSV: x"), "Malformed CSV: x");
});

test("says why a paste made no list, as it was typed", () => {
  const none = "No table was made, because no row could be added.";
  assert.equal(
    nothingAdded(`${none} 2 rows: invalid domain (lines 2, 3).`, [
      "-acme.example",
      "x".repeat(2000),
    ]),
    `No list was made. Not a valid website address: “-acme.example”, “${"x".repeat(60)}…”. Write them like acme.com.`,
  );
  assert.equal(
    nothingAdded(
      `${none} 6 rows: invalid domain (lines 2, 3, 4, 5, 7 and more). 1 row: missing or oversized key (line 6).`,
      ["a", "b", "c", "d", "e", "f", "g"],
    ),
    "No list was made. Not a valid website address: “a”, “b”, “c”, “d”, “e” and 2 more. Write them like acme.com.",
  );
  assert.equal(nothingAdded("Failed to fetch", ["a"]), "Failed to fetch");
});

test("explains a key that does not match the table", () => {
  assert.equal(
    importError("Mapping and key must match the existing table", "Companies"),
    "These rows do not use the same row key as “Companies”. Pick the key that table was made with, or make a new table.",
  );
  assert.equal(importError("Table not found", "Companies"), "Table not found");
});

test("writes the formula that Google Sheets needs", () => {
  assert.equal(
    sheetFormula("https://app.example.com", "/v1/sheets/abc.csv"),
    '=IMPORTDATA("https://app.example.com/api/v1/sheets/abc.csv")',
  );
});

test("finds a value whose letters could not be read", () => {
  assert.equal(unreadable("Name;Site\nMüller;a.example\n"), "");
  for (const mark of [",", ";", "\t"])
    assert.equal(
      unreadable(`Name${mark}Site\nM\ufffdller${mark}a.example\n`),
      "M\ufffdller",
    );
  assert.equal(unreadable("Name\nCaf\ufffd"), "Caf\ufffd");
  const long = unreadable("x".repeat(500) + "\ufffd" + "y".repeat(500));
  assert.ok(long.includes("\ufffd") && long.length <= 41);
});
