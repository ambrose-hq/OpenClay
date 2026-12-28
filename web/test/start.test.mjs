import assert from "node:assert/strict";
import test from "node:test";
import {
  askForStar,
  lastList,
  remember,
  remembered,
  steps,
} from "../app/lib/start.js";

const empty = { role: "owner", keys: 0, tables: 0, team: 1 };
const ids = (state) => steps(state, {}).map((card) => card.id);

test("GitHub comes second, and members only see what they can do", () => {
  assert.deepEqual(ids(empty), ["key", "github", "list", "invite"]);
  assert.deepEqual(ids({ ...empty, role: "member" }), ["github", "list"]);
  // Without sign-in there is no team to invite anyone to.
  assert.ok(!ids({ ...empty, role: "local" }).includes("invite"));
});

test("a step is done when the work is, and a link when it was opened", () => {
  const done = (state, opened) =>
    steps(state, opened)
      .filter((card) => card.done)
      .map((card) => card.id);
  assert.deepEqual(done(empty, {}), []);
  assert.deepEqual(
    done({ role: "owner", keys: 1, tables: 2, team: 2 }, { github: true }),
    ["key", "github", "list", "invite"],
  );
});

test("a link goes to a page of ours, not to the front of another site", () => {
  for (const { link } of steps(empty, {}))
    if (link) assert.notEqual(new URL(link).pathname, "/");
});

test("asks for a star once, and only after a run that answered something", () => {
  const run = { status: "completed", done: 3 };
  assert.ok(askForStar(run, {}));
  assert.ok(!askForStar(undefined, {}));
  assert.ok(!askForStar({ status: "running", done: 3 }, {}));
  assert.ok(!askForStar({ status: "completed", done: 0 }, {}));
  assert.ok(!askForStar(run, { asked: true }));
  assert.ok(!askForStar(run, { github: true }));
});

test("remembers choices, and copes when storage is blocked", () => {
  const saved = {};
  const store = () => ({
    getItem: (name) => saved[name] ?? null,
    setItem: (name, value) => (saved[name] = value),
  });
  remember(store, { github: true });
  assert.deepEqual(remember(store, { hidden: true }), {
    github: true,
    hidden: true,
  });
  assert.deepEqual(remembered(store), { github: true, hidden: true });
  const blocked = () => {
    throw new Error("SecurityError");
  };
  assert.deepEqual(remembered(blocked), {});
  assert.deepEqual(remember(blocked, { asked: true }), { asked: true });
});

test("a reload opens the list that was open, while it still exists", () => {
  const saved = {};
  const store = () => ({
    getItem: (name) => saved[name] ?? null,
    setItem: (name, value) => (saved[name] = String(value)),
  });
  const tables = [{ id: 9 }, { id: 4 }];
  assert.equal(lastList(store).read(tables), undefined);
  lastList(store).keep(4);
  assert.equal(lastList(store).read(tables), 4);
  assert.equal(lastList(store).read([{ id: 9 }]), undefined);
  const blocked = () => {
    throw new Error("SecurityError");
  };
  lastList(blocked).keep(4);
  assert.equal(lastList(blocked).read(tables), undefined);
});
