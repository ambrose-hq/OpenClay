import assert from "node:assert/strict";
import { test } from "node:test";
import {
  checkFile,
  importError,
  problemText,
  sameFields,
  sheetFormula,
  skippedRows,
  summary,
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

test("leaves other files to the server", () => {
  checkFile("Company,Domain\nAcme,acme.example");
  checkFile("Company,Domain\rAcme,acme.example");
  checkFile('"Two\nlines","A ""quoted"" one"\nAcme,acme.example');
  checkFile("Company,Domain\nCaf\ufffd,cafe.example");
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
