import assert from "node:assert/strict";
import { test } from "node:test";
import {
  checkSize,
  clayError,
  parseSites,
  repeats,
  sitesCSV,
} from "../app/lib/lists.js";

test("splits pasted websites on new lines, commas and spaces", () => {
  assert.deepEqual(
    parseSites(
      " acme.example, https://www.ACME.example/about\r\n\n\tb.example\u00a0c.example,,",
    ),
    [
      "acme.example",
      "https://www.ACME.example/about",
      "b.example",
      "c.example",
    ],
  );
});

test("refuses a paste with no websites in it", () => {
  for (const text of ["", "  \n\t ", " , ,"])
    assert.throws(
      () => parseSites(text),
      /Paste at least one website address\./,
    );
  for (const text of [
    "not a site",
    "not a site.",
    "ann@acme.example",
    "1.5 10.0.0.1",
    "...",
    "ftp://acme.example",
    "www.acme",
    "http://www.acme/about",
  ])
    assert.throws(
      () => parseSites(text),
      /None of this looks like a website address\. Write them like acme\.com\./,
      text,
    );
});

test("keeps the whole paste when only some of it is a website", () => {
  assert.deepEqual(parseSites("acme.example not a site"), [
    "acme.example",
    "not",
    "a",
    "site",
  ]);
});

test("takes every kind of address the server takes", () => {
  for (const site of [
    "acme.example",
    "WWW.Acme.example.",
    "HTTPS://acme.example:8080/a?b=c#d",
    "acme.example/about",
    "xn--bcher-kva.example",
    "b\u00fccher.example",
    "bu\u0308cher.example",
    "\u4f8b\u3048.\u30c6\u30b9\u30c8",
    "acme\u3002example",
    "acme\uff0eexample",
    "acme\uff61example",
    "www.acme.example",
    "1.example",
    "acme.example1",
  ])
    assert.deepEqual(parseSites(site), [site]);
});

test("refuses text that is too big to send", () => {
  const message = "This is too big for one import. Split it into parts.";
  checkSize("a,b\n1,2\n");
  checkSize("x".repeat(10_000_000));
  // Line breaks, quotes and accents take more room when sent.
  for (const text of [
    "x".repeat(10_000_001),
    "1,2\n".repeat(2_150_000),
    '"'.repeat(5_300_000),
    "\u00e9".repeat(5_300_000),
  ])
    assert.throws(() => checkSize(text), { message });
});

test("writes one quoted website per line under a domain header", () => {
  assert.equal(
    sitesCSV(["a.example", '=x"y.example']),
    'domain\n"a.example"\n"=x""y.example"\n',
  );
});

test("explains why a Clay export was refused", () => {
  const says = (message, field) => clayError(message, field);
  assert.equal(
    says("Unexpected number of fields at CSV line 1204"),
    "Line 1,204 has more or fewer values than there are headers. Fix that line, or export it from Clay again.",
  );
  assert.equal(
    says("Invalid row key at CSV line 5", "Website"),
    "Line 5 has no value for “Website”, or a very long one. Fix that line, choose another field, or keep every row.",
  );
  assert.equal(
    says("Invalid or oversized field at CSV line 9"),
    "The file cannot be read at line 9. Look for a missing or extra quote mark there or above it, or a very long value.",
  );
  assert.equal(
    says("Choose a named UTF-8 export without null characters"),
    "This does not look like a CSV file. Save it as CSV UTF-8 and try again.",
  );
  assert.equal(
    says("Choose 1 to 256 columns with headers up to 512 characters"),
    "This file has too many columns, or a very long header. The limits are 256 columns and 512 characters.",
  );
  assert.equal(
    says("Export at least one data row"),
    "This file has headers but no rows.",
  );
  assert.equal(says("Something new"), "Something new");
});

test("says which lines repeat a value", () => {
  assert.equal(repeats([], "Website"), "");
  assert.equal(
    repeats([3], "Website"),
    "Line 3 repeats a “Website” from above, so it will be skipped.",
  );
  assert.equal(
    repeats([3, 7, 1200], "Website"),
    "Lines 3, 7 and 1,200 repeat a “Website” from above, so they will be skipped.",
  );
  assert.equal(
    repeats(
      Array.from({ length: 25 }, (_, i) => i + 2),
      "Website",
    ),
    "Lines 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 and 15 more repeat a “Website” from above, so they will be skipped.",
  );
});
