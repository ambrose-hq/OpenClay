import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { controlRun, lastTry, runText, updateCost } from "../app/lib/runs.js";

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

test("a cell's last try can be missing without an error", async () => {
  const last = { run_id: 5, status: "failed", reason: "other" };
  globalThis.fetch = async (path) => {
    sent.push(path);
    return Response.json(last);
  };
  assert.deepEqual(await lastTry("/tables/3/cells/8/2"), last);
  assert.deepEqual(sent, ["/api/v1/tables/3/cells/8/2/last-try"]);
  globalThis.fetch = async () => Response.json(null);
  assert.equal(await lastTry("/tables/3/cells/8/2"), null);
  globalThis.fetch = async () => new Response("", { status: 500 });
  assert.equal(await lastTry("/tables/3/cells/8/2"), null);
  globalThis.fetch = async () => {
    throw new TypeError("offline");
  };
  assert.equal(await lastTry("/tables/3/cells/8/2"), null);
});

const finished = {
  status: "completed",
  done: 30,
  skipped: 6,
  failed: 0,
  unsupported: 0,
  total: 36,
  spent: "0",
  reserved: "0",
};

test("a clean run says only what was checked and spent", () => {
  assert.equal(
    runText(finished),
    "Finished, 36 of 36 answers checked, $0 spent",
  );
});

test("problems and money set aside show only when there are some", () => {
  assert.equal(
    runText({
      ...finished,
      status: "running",
      done: 1200,
      failed: 2,
      unsupported: 3,
      total: 5000,
      spent: "0.5",
      reserved: "0.02",
    }),
    "Running, 1,211 of 5,000 answers checked, 2 failed, 3 missing a fact they need, $0.5 spent, $0.02 set aside",
  );
});

test("failures say why, and read as before without a reason", () => {
  const failed = { ...finished, done: 27, failed: 3 };
  assert.equal(
    runText({ ...failed, failures: { "no_key:openai": 3 } }),
    "Finished, 36 of 36 answers checked, 3 failed: no OpenAI key is saved, $0 spent",
  );
  assert.match(
    runText({ ...failed, failures: { other: 1, "too_many:serper": 2 } }),
    /, 3 failed: Serper reported too many requests \(2\), something went wrong \(1\), \$0 spent$/,
  );
  for (const failures of [undefined, null, {}])
    assert.equal(
      runText({ ...failed, failures }),
      "Finished, 36 of 36 answers checked, 3 failed, $0 spent",
    );
});

test("a paused run says why, even for a reason with no words yet", () => {
  const paused = { ...finished, status: "paused", done: 0 };
  assert.match(
    runText({ ...paused, reason: "budget" }),
    /^Paused because the budget ran out, 6 of 36/,
  );
  assert.match(
    runText({ ...paused, reason: "cell budget" }),
    /^Paused because one answer could cost more than “Per cell” allows, 6 of 36/,
  );
  assert.match(runText({ ...paused, reason: "new" }), /^Paused because new,/);
});

test("updating answers says what it can spend before anyone presses it", () => {
  const says = (budget, cell_budget) => updateCost({ budget, cell_budget });
  assert.equal(
    says("5", "0.1"),
    "Updating can spend up to $5, your budget above.",
  );
  assert.match(
    says("0", "0.1"),
    /^Updating spends nothing, because your budget/,
  );
  assert.match(
    says("", "0.1"),
    /^Updating spends nothing, because your budget/,
  );
  assert.match(says("5", "0"), /^Updating spends nothing, because “Per cell”/);
});
