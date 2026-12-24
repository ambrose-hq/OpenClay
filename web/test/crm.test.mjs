import assert from "node:assert/strict";
import test from "node:test";
import { cameFrom, importAll } from "../app/lib/crm.js";
import { summary } from "../app/lib/imports.js";

const part = (next_cursor, inserted, updated = 0) => ({
  table_id: 9,
  next_cursor,
  inserted,
  updated,
});

test("every part goes into one table, and the result adds up", async () => {
  const parts = [part("a", 5000), part(null, 20, 3)];
  const sent = [];
  const seen = [];
  const report = await importAll(
    async (path, body) => (sent.push([path, body]), parts.shift()),
    "hubspot",
    {},
    { name: "CRM" },
    (n) => seen.push(n),
  );
  assert.deepEqual(sent, [
    ["/v1/tables/import/crm/hubspot", { name: "CRM" }],
    ["/v1/tables/import/crm/hubspot", { table_id: 9, cursor: "a" }],
  ]);
  assert.deepEqual(seen, [5000, 5023]);
  assert.equal(summary(report), "5,020 rows added. 3 rows updated.");
});

test("trying again after a failure carries on where it stopped", async () => {
  const state = {};
  const replies = [part("a", 10), new Error("offline"), part(null, 5)];
  const sent = [];
  const send = async (path, body) => {
    sent.push(body);
    const reply = replies.shift();
    if (reply instanceof Error) throw reply;
    return reply;
  };
  const go = () =>
    importAll(send, "salesforce", state, { name: "A" }, () => {});
  await assert.rejects(go, /offline/);
  assert.equal((await go()).inserted, 15);
  assert.deepEqual(sent[2], { table_id: 9, cursor: "a" });
});

test("only a table from the same CRM can be updated", () => {
  assert.equal(cameFrom({ fields: ["hubspot_id", "domain"] }, "hubspot"), true);
  assert.equal(cameFrom({ fields: ["domain"] }, "hubspot"), false);
  assert.equal(cameFrom(null, "hubspot"), false);
});
