import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { controlRun } from "../app/lib/runs.js";

const limits = { budget: "5", cell_budget: "0.1" };
const realFetch = globalThis.fetch;
let sent;

beforeEach(() => {
  sent = [];
  globalThis.fetch = async (path, { method, headers, body }) => {
    sent.push({ path, method, headers, body });
    return Response.json({});
  };
});
afterEach(() => {
  globalThis.fetch = realFetch;
});

test("stops a run without a body, because the server refuses an empty one", async () => {
  await controlRun("stop", "/tables/3", 7, limits);
  assert.deepEqual(sent, [
    {
      path: "/api/runs/7/stop",
      method: "POST",
      headers: {},
      body: undefined,
    },
  ]);
});

test("sends both budgets when a run starts or resumes", async () => {
  await controlRun("start", "/tables/3", undefined, limits);
  await controlRun("resume", "/tables/3", 7, limits);
  assert.deepEqual(
    sent.map(({ path, method, body }) => [path, method, JSON.parse(body)]),
    [
      ["/api/tables/3/runs", "POST", limits],
      ["/api/runs/7/resume", "POST", limits],
    ],
  );
});
