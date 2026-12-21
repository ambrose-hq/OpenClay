import test from "node:test";
import assert from "node:assert/strict";
import { OpenClay } from "./dist/index.js";

test("scopes requests, uses bearer auth, and handles API failures", async () => {
  const calls = [];
  const client = new OpenClay("https://example.invalid/api/", "sample", async (url, init) => {
    calls.push([url, init]);
    return calls.length === 3 ? Response.json({ message: "Unknown table" }, {status:404}) : Response.json({});
  });
  await client.simulate(2, {name:"preview", criterion:{name:"fit", formula:"employees > 50"}});
  await client.history(2,3,4);
  assert.equal(calls[0][0], "https://example.invalid/api/v1/tables/2/simulate");
  assert.equal(calls[0][1].headers.Authorization, "Bearer sample");
  assert.equal(JSON.parse(calls[0][1].body).name, "preview");
  assert.equal(calls[1][0], "https://example.invalid/api/v1/tables/2/cells/3/4");
  await assert.rejects(client.table(999), /Unknown table/);
});
