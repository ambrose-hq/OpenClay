import assert from "node:assert/strict";
import test from "node:test";
import { openSample, researchDate, sampleRule } from "../app/lib/sample.js";

test("one click opens the table returned by the sample endpoint", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(url, "/api/v1/tables/sample");
    assert.equal(init.method, "POST");
    assert.deepEqual(JSON.parse(init.body), {});
    return Response.json({ table_id: 37 });
  });
  const opened = [];
  await openSample((id) => opened.push(id));
  assert.deepEqual(opened, [37]);
  assert.equal(fetch.mock.callCount(), 1);
});

test("the research date stays on its calendar day", () => {
  assert.equal(researchDate("2026-12-20"), "December 20, 2026");
});

test("only sample previews offer a formula based on saved research values", () => {
  const table = {
    columns: [
      { id: 1, kind: "reasoning", name: "fit", value_type: "bool" },
      { id: 2, kind: "research", name: "headcount", value_type: "number" },
      { id: 3, kind: "research", name: "hiring", value_type: "bool" },
    ],
    rows: [500, null, 20, 90].map((count) => ({ values: { 2: count } })),
  };
  assert.equal(sampleRule(table), "");
  table.sample_researched_on = "2026-12-20";
  assert.equal(sampleRule(table), "headcount >= 90");
  table.rows = [];
  assert.equal(sampleRule(table), "hiring");
});
