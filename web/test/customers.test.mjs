import assert from "node:assert/strict";
import test from "node:test";
import { standing } from "../app/lib/customers.js";

test("a company is invited until someone joins", () => {
  const sent_at = "2026-12-25T12:00:00Z";
  assert.match(standing({ sent_at, joined_at: null }), /^Invited .*2026/);
  assert.match(
    standing({ sent_at, joined_at: "2027-01-02T12:00:00Z" }),
    /^Joined .*2027/,
  );
});
