import assert from "node:assert/strict";
import test from "node:test";
import {
  buildPush,
  cameFrom,
  importAll,
  placeFor,
  pushAll,
  pushed,
  suggest,
} from "../app/lib/crm.js";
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

test("each CRM gets likely names, except the one that makes up its own", () => {
  assert.equal(suggest("hubspot", "Good fit?"), "good_fit");
  assert.equal(suggest("salesforce", "good_fit"), "good_fit__c");
  assert.equal(suggest("attio", "2nd size"), "nd_size");
  assert.equal(suggest("pipedrive", "good_fit"), "");
  assert.equal(suggest("hubspot", "大小"), "");
});

test("a push names only what was chosen, and says what is missing", () => {
  const form = {
    chosen: ["good_fit", "size"],
    places: { size: " staff " },
    only: "good_fit",
    site: "domain",
  };
  const mapping = { good_fit: "good_fit", size: "staff" };
  assert.deepEqual(buildPush("hubspot", form), {
    mapping,
    only: "good_fit",
    domain_field: "domain",
    create_properties: true,
  });
  assert.deepEqual(buildPush("attio", { ...form, only: "" }), { mapping });
  assert.equal(buildPush("salesforce", form).create_properties, undefined);
  const fails = (provider, change, message) =>
    assert.throws(() => buildPush(provider, { ...form, ...change }), message);
  fails("hubspot", { chosen: [] }, /at least one/);
  fails("pipedrive", {}, /Pipedrive field for Good fit/);
  fails("hubspot", { places: { size: "good_fit" } }, /Two columns/);
});

test("the result of a push reads as a sentence", () => {
  assert.equal(
    pushed("attio", { updated: 1, created: 0, left_out: 2 }),
    "1 company updated in Attio. 2 companies left out, because the proof was not accepted.",
  );
  assert.equal(
    pushed("salesforce", { updated: 1200, created: 3, failed: [{}] }),
    "1,200 companies updated in Salesforce, 3 companies added. Salesforce refused 1 company.",
  );
  assert.match(pushed("hubspot", { test_mode: true, rows: 9 }), /Test mode/);
});

test("a column goes to the field with its name, or a new one in HubSpot", () => {
  const fields = [
    { key: "a1b2", label: "Good Fit" },
    { key: "size", label: "Company size" },
  ];
  assert.equal(placeFor("pipedrive", "good_fit", fields), "a1b2");
  assert.equal(placeFor("attio", "size", fields), "size");
  assert.equal(placeFor("salesforce", "news", fields), "");
  assert.equal(placeFor("hubspot", "news", fields), "news");
  assert.equal(placeFor("salesforce", "news", null), "news__c");
});

test("a large table is sent in parts that add up", async () => {
  const parts = [
    { updated: 50, created: 0, left_out: 2, failed: ["7"], next_cursor: "c" },
    { updated: 9, created: 0, left_out: 1, next_cursor: null },
  ];
  const sent = [];
  const send = async (path, body) => (sent.push(body), parts.shift());
  const sum = await pushAll(send, "/p", { mapping: {} }, () => {});
  assert.deepEqual(sent, [{ mapping: {} }, { mapping: {}, cursor: "c" }]);
  assert.deepEqual(sum, {
    updated: 59,
    created: 0,
    left_out: 3,
    failed: ["7"],
  });
  const stops = async (path, { cursor }) => {
    if (cursor) throw new Error("Limit reached.");
    return { updated: 25, created: 0, left_out: 0, next_cursor: "c" };
  };
  await assert.rejects(
    pushAll(stops, "/p", {}, () => {}),
    /^Error: Limit reached\. 25 companies updated before it stopped\.$/,
  );
});
