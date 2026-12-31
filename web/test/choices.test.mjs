import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { EVERYTHING, notes, priceText, select } from "../app/lib/choices.js";
import { controlRun, estimateRun } from "../app/lib/runs.js";

const filters = [{ column_id: 2, op: "eq", value: true }];
const columns = [{ id: 1 }, { id: 2 }, { id: 3 }];
const page = { filters, matching: 4, columns };
const pick = (choice, on = page) => select({ ...EVERYTHING, ...choice }, on);

test("the plain choice sends nothing, which is what Start run always sent", () => {
  assert.deepEqual(pick({}), { selection: {} });
  assert.deepEqual(pick({}, { ...page, matching: undefined, problem: "No" }), {
    selection: {},
  });
});

test("each choice becomes its own part of the request", () => {
  assert.deepEqual(
    pick({
      rows: "matching",
      many: "first",
      first: "10",
      only: "blank",
      which: "some",
      ids: [3, 1],
    }),
    {
      selection: {
        run_if: filters,
        first: 10,
        only: "blank",
        column_ids: [1, 3],
      },
    },
  );
});

test("the matching rows cannot start while the filters are read or refused", () => {
  const matching = { rows: "matching" };
  assert.match(
    pick(matching, { ...page, matching: undefined }).problem,
    /Finding the rows/,
  );
  assert.equal(
    pick(matching, { ...page, matching: undefined, problem: "Too long." })
      .problem,
    "Too long.",
  );
  // No match is an answer. The estimate then says that there is nothing to run.
  assert.deepEqual(pick(matching, { ...page, matching: 0 }), {
    selection: { run_if: filters },
  });
});

test("without a filter the matching rows never become every row", () => {
  for (const rows of ["matching", ""])
    assert.deepEqual(pick({ rows }, { filters: [], columns }), {
      problem: "The filters are gone. Choose which rows to run.",
    });
  assert.match(pick({ rows: "" }).problem, /Choose which rows/);
});

test("the first rows need a whole number from 1", () => {
  const first = (text) => pick({ many: "first", first: text });
  for (const text of ["", " ", "0", "-3", "1.5", "1e3", "ten", "1000001"])
    assert.match(first(text).problem, /whole number from 1 to 1,000,000/, text);
  assert.deepEqual(first("1").selection, { first: 1 });
  assert.deepEqual(first("1000000").selection, { first: 1000000 });
  // What was typed does not matter while all rows are chosen.
  assert.deepEqual(pick({ many: "all", first: "" }).selection, {});
});

test("no ticked column, or only deleted ones, starts nothing", () => {
  for (const ids of [[], [9]])
    assert.deepEqual(pick({ which: "some", ids }), {
      problem: "Tick at least one column.",
    });
});

const realFetch = globalThis.fetch;
let sent;
beforeEach(() => {
  sent = [];
  globalThis.fetch = async (path, { body }) => {
    sent.push([path, JSON.parse(body)]);
    return Response.json({});
  };
});
afterEach(() => {
  globalThis.fetch = realFetch;
});

const limits = { budget: "5", cell_budget: "0.1" };

test("the price and the start get the same choices, and only the start a budget", async () => {
  const { selection } = pick({ rows: "matching", many: "first" });
  await estimateRun("/tables/3", selection);
  await controlRun("start", "/tables/3", undefined, limits, selection);
  assert.deepEqual(sent, [
    ["/api/tables/3/runs/estimate", { run_if: filters, first: 10 }],
    ["/api/tables/3/runs", { ...limits, run_if: filters, first: 10 }],
  ]);
});

test("no combination of choices sends an empty list", async () => {
  const states = [
    page,
    { ...page, matching: 0 },
    { ...page, matching: undefined },
    { ...page, matching: undefined, problem: "Refused." },
    { filters: [], columns },
    { filters: [], columns: [] },
  ];
  for (const state of states)
    for (const rows of ["every", "matching", ""])
      for (const many of ["all", "first"])
        for (const first of ["10", "0", ""])
          for (const only of ["all", "blank", "failed"])
            for (const which of ["all", "some"])
              for (const ids of [[], [9], [1]]) {
                const choice = { rows, many, first, only, which, ids };
                const { selection, problem } = select(choice, state);
                assert.notEqual(!selection, !problem);
                if (!selection) continue;
                // Never wider than what was asked for.
                assert.equal(rows === "matching", "run_if" in selection);
                assert.equal(which === "some", "column_ids" in selection);
                assert.equal(many === "first", "first" in selection);
                await estimateRun("/t", selection);
                await controlRun("start", "/t", undefined, limits, selection);
              }
  assert.ok(sent.length > 100);
  for (const [, body] of sent)
    for (const value of Object.values(body))
      assert.ok(!Array.isArray(value) || value.length > 0);
});

test("an empty list is refused before it is sent, because it means everything", () => {
  for (const key of ["row_ids", "column_ids", "run_if"]) {
    assert.throws(() => estimateRun("/t", { [key]: [] }), /Nothing is chosen/);
    assert.throws(
      () => controlRun("start", "/t", undefined, limits, { [key]: [] }),
      /Nothing is chosen/,
    );
  }
  assert.deepEqual(sent, []);
});

const reply = {
  rows: 10,
  cells: 20,
  estimated_cost: "0.42",
  unpriced_cells: 0,
  memory_hits: 0,
};
const say = (change, more) =>
  priceText({ ...reply, ...change }, { budget: "5", each: "1", ...more });

test("a price is always about, and counts cells to check", () => {
  assert.equal(say({})[0], "About $0.42 for 10 rows, with 20 cells to check.");
  assert.equal(
    say({ rows: 1, cells: 1, estimated_cost: "0" })[0],
    "About $0 for 1 row, with 1 cell to check.",
  );
  assert.equal(
    say({ rows: 2000, cells: 4000, estimated_cost: "0.00001" })[0],
    "Less than $0.0001 for 2,000 rows, with 4,000 cells to check.",
  );
});

test("says how high the price can go when several services may be asked", () => {
  const text = say({ estimated_cost: "0.05", highest_cost: "0.08" }).join(" ");
  assert.match(text, /^About \$0\.05 for .*It can reach \$0\.08\./);
  for (const highest_cost of ["0.05", "0.0500", null, undefined])
    assert.doesNotMatch(
      say({ estimated_cost: "0.05", highest_cost }).join(" "),
      /can reach/,
    );
});

test("a rough price says why it is rough", () => {
  const [price, why] = say({ rough: true });
  assert.match(price, /^Roughly \$0\.42 for 10 rows/);
  assert.match(why, /has not been paid for here before/);
  assert.match(why, /real cost can be higher/);
});

test("an unknown price shows no amount, and says what to do", () => {
  const unknown = { estimated_cost: null, unpriced_cells: 12 };
  const lines = say(unknown);
  assert.equal(
    lines[0],
    "The price is not known yet for 12 of 20 cells to check, in 10 rows.",
  );
  assert.match(
    lines[1],
    /can fail\. Add the missing price or search key first\./,
  );
  assert.doesNotMatch(lines.join(" "), /\$/);
  assert.match(
    say({ ...unknown, unpriced_cells: 1, cells: 1, rows: 1 })[0],
    /for 1 of 1 cell to check, in 1 row\./,
  );
  const named = say(unknown, {
    missing: ["serper", "openai/MODEL/input"],
  }).join(" ");
  assert.match(
    named,
    /Saved keys with no price in OPENCLAY_PRICES: serper, openai\/MODEL\/input\./,
  );
  assert.match(named, /MODEL stands for the model's name/);
  assert.doesNotMatch(
    say(unknown, { missing: ["serper", "pdl"] }).join(" "),
    /MODEL/,
  );
  // The keys can hold every price while a search key is missing.
  assert.doesNotMatch(lines.join(" "), /OPENCLAY_PRICES/);
});

test("answers from company memory are counted, also when the price is unknown", () => {
  assert.match(say({ memory_hits: 3 }).join(" "), /3 cells come free from/);
  assert.match(
    say({ memory_hits: 1, estimated_cost: null, unpriced_cells: 2 }).join(" "),
    /1 cell comes free from company memory/,
  );
  assert.doesNotMatch(say({}).join(" "), /memory/);
});

test("nothing to run says why, and never a price", () => {
  const none = { rows: 0, cells: 0, estimated_cost: "0" };
  const why = (selection) => say(none, { selection });
  assert.deepEqual(why({}), ["Nothing to run. This table has no rows."]);
  assert.deepEqual(why({ run_if: filters }), [
    "Nothing to run. No rows match the filters.",
  ]);
  assert.deepEqual(why({ only: "blank" }), [
    "Nothing to run. No row has an empty answer in the chosen columns.",
  ]);
  // The filters can be the reason too, so do not only blame the answers.
  assert.deepEqual(why({ only: "blank", run_if: filters }), [
    "Nothing to run. No matching row has an empty answer in the chosen columns.",
  ]);
  assert.deepEqual(why({ only: "failed", run_if: filters }), [
    "Nothing to run. No matching row has an answer whose last try failed in the chosen columns.",
  ]);
});

test("more than the budget says that the run will probably pause", () => {
  const warned = /more than the budget, so the run will probably pause/;
  assert.match(say({}, { budget: "0.41" }).join(" "), warned);
  assert.match(say({}, { budget: "" }).join(" "), warned);
  assert.doesNotMatch(say({}, { budget: "0.42" }).join(" "), warned);
});

test("a paid run always says that it can pause early, and a free one never", () => {
  const early = /can pause before the budget is reached.*“Per cell” pauses it/;
  assert.match(say({}).join(" "), early);
  assert.match(say({}, { budget: "0" }).join(" "), early);
  assert.doesNotMatch(
    say({ estimated_cost: "0" }, { budget: "0", each: "0" }).join(" "),
    /pause/,
  );
  assert.doesNotMatch(
    say({ estimated_cost: "0E-20" }, { budget: "0", each: "0" }).join(" "),
    /pause/,
  );
});

test("a column's own condition can change the price, even one of $0", () => {
  const warned = /^If a column runs only on some rows, the price can change/;
  const lines = (change, more) =>
    say(change, more).filter((line) => warned.test(line)).length;
  assert.equal(lines({}, { columns: 2 }), 1);
  assert.equal(lines({ estimated_cost: "0" }, { columns: 2 }), 1);
  // A condition only changes with the answers of another column.
  assert.equal(lines({}, { columns: 1 }), 0);
  assert.equal(lines({ estimated_cost: null }, { columns: 2 }), 0);
  assert.equal(lines({ rows: 0 }, { columns: 2 }), 0);
});

test("a limit per cell under the average price is pointed out", () => {
  const low = /“Per cell” is lower than/;
  assert.match(say({}, { each: "0.01" }).join(" "), low);
  assert.doesNotMatch(say({}, { each: "0.03" }).join(" "), low);
});

test("without an amount per cell, paid answers will not run", () => {
  const words =
    "“Per cell” is the most that one answer may cost. It is $0, so paid answers will not run, and the run pauses at the first one.";
  const unknown = { estimated_cost: null, unpriced_cells: 12 };
  for (const each of ["0", "", "0.00"]) {
    for (const budget of ["5", "0"])
      // Straight after the price, where it is read before the start.
      assert.equal(say({}, { budget, each })[1], words);
    assert.ok(say(unknown, { each }).includes(words));
    assert.doesNotMatch(say({}, { each }).join(" "), /is lower than/);
    assert.doesNotMatch(
      say({ estimated_cost: "0" }, { each }).join(" "),
      /Per cell/,
    );
    assert.doesNotMatch(
      say({ rows: 0, cells: 0 }, { each }).join(" "),
      /Per cell/,
    );
  }
  assert.ok(!say({}, { each: "0.01" }).includes(words));
  assert.ok(!say(unknown, { each: "0.01" }).includes(words));
});

test("the notes explain what a choice leaves out", () => {
  const about = (choice, sorted = false) =>
    notes({ ...EVERYTHING, ...choice }, { sorted });
  assert.equal(about({}, true).many, "");
  assert.equal(about({ many: "first" }).many, "");
  assert.match(about({ many: "first" }, true).many, /order they were added/);
  for (const only of ["blank", "failed"])
    assert.match(
      about({ many: "first", only }).many,
      /^The first rows that need it, not the first rows of the table\./,
    );
  assert.match(about({ many: "first", only: "blank" }).many, /come up again/);
  assert.doesNotMatch(
    about({ many: "first", only: "failed" }).many,
    /come up again/,
  );
  assert.match(about({}).only, /^Skips answers that are up to date/);
  assert.match(about({ only: "blank" }).only, /can cost money each time/);
  // A column can have its own condition, which skips a cell and leaves it empty.
  assert.match(
    about({ only: "blank" }).only,
    /“When it runs” setting skips are free and stay empty, so they are picked again/,
  );
  assert.match(about({ only: "failed" }).only, /“Missing a fact they need”/);
  assert.equal(about({}).which, "");
  const facts = "Also runs the facts these columns need";
  const some = (only) => about({ which: "some", only }).which;
  assert.equal(some("all"), facts + ".");
  assert.equal(some("blank"), facts + ", where those are empty too.");
  assert.equal(some("failed"), facts + ", where those failed too.");
});
