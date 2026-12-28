import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { domainOf, problem, step } from "../app/lib/company.js";

test("only the domain of an address is sent", () => {
  assert.equal(domainOf(" Ann@Acme.example "), "acme.example");
});

test("every code the server can send has words", () => {
  const read = (name) =>
    readFileSync(new URL(`../../api/${name}.py`, import.meta.url), "utf8");
  const codes = [
    ...read("company_login").matchAll(/(?:sign_in_page|Refused)\("([^"]+)"\)/g),
    ...read("signin").matchAll(/sign-in#([a-z-]+)/g),
  ].map(([, code]) => code);
  assert.ok(codes.length > 5);
  for (const code of codes) assert.ok(problem("#" + code), code);
  assert.equal(problem(""), "");
  assert.equal(problem("#other"), "");
  assert.equal(problem("#constructor"), "");
});

test("the setup goes one step at a time", () => {
  assert.equal(step(null), "provider");
  assert.equal(step({ verified: false }), "domain");
  assert.equal(step({ verified: true, worked_at: null }), "try");
  assert.equal(step({ verified: true, worked_at: "2026-12-25" }), "done");
});
