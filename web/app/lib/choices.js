import { money } from "./format.js";

/** What "Start run" always did: every row, all answers, every column. */
export const EVERYTHING = {
  rows: "every",
  many: "all",
  first: "10",
  only: "all",
  which: "all",
  ids: [],
};
const MOST_ROWS = 1000000;
const count = (n, word) =>
  `${n.toLocaleString("en-US")} ${word}${n === 1 ? "" : "s"}`;

/**
 * Turn the choices into what to send, or say what is still missing. The server
 * reads an empty list as "everything", so a list with nothing in it is a problem.
 * `matching` is undefined while the filters are read, and when they are refused.
 */
export function select(choice, { filters, matching, problem, columns }) {
  const selection = {};
  if (choice.rows !== "every") {
    if (!filters.length)
      return { problem: "The filters are gone. Choose which rows to run." };
    if (choice.rows !== "matching")
      return { problem: "Choose which rows to run." };
    if (matching === undefined)
      return { problem: problem || "Finding the rows that match…" };
    selection.run_if = filters;
  }
  if (choice.many === "first") {
    const first = Number(choice.first);
    if (!/^\d+$/.test(choice.first) || first < 1 || first > MOST_ROWS)
      return {
        problem: `For the first rows, enter a whole number from 1 to ${MOST_ROWS.toLocaleString("en-US")}.`,
      };
    selection.first = first;
  }
  if (choice.only !== "all") selection.only = choice.only;
  if (choice.which === "some") {
    // Someone else can delete a column that is ticked here.
    const ids = columns
      .map((c) => c.id)
      .filter((id) => choice.ids.includes(id));
    if (!ids.length) return { problem: "Tick at least one column." };
    selection.column_ids = ids;
  }
  return { selection };
}

const NEEDS = {
  blank: "an empty answer",
  failed: "an answer whose last try failed",
};
const ANSWERS = {
  all: "Skips answers that are up to date. Tries empty ones again, which can cost money.",
  blank:
    "Searches again where nothing was found, which can cost money each time. Rows that a column's “When it runs” setting skips are free and stay empty, so they are picked again each time.",
  failed:
    "Also runs empty rules that need a retried fact. “Missing a fact they need” is not a failure, and nor is a search that found nothing. For those, choose “Only empty ones”.",
};
const FACTS = {
  all: ".",
  blank: ", where those are empty too.",
  failed: ", where those failed too.",
};

/** What each choice leaves out or also does, in the words of the run's status. */
export function notes({ many, only, which }, { sorted }) {
  const first = [
    only !== "all" &&
      "The first rows that need it, not the first rows of the table.",
    only === "blank" && "Rows that stay empty come up again next time.",
    sorted &&
      "Takes rows in the order they were added, not the order on the Grid.",
  ];
  return {
    many: many === "first" ? first.filter(Boolean).join(" ") : "",
    only: ANSWERS[only],
    which:
      which === "some"
        ? "Also runs the facts these columns need" + FACTS[only]
        : "",
  };
}

function nothing({ only, run_if }) {
  if (only)
    return `No ${run_if ? "matching row" : "row"} has ${NEEDS[only]} in the chosen columns.`;
  return run_if ? "No rows match the filters." : "This table has no rows.";
}

/**
 * Say what the server's estimate means, the price first. An unknown price never
 * shows an amount. `missing` names prices that the saved keys still need, and
 * `columns` counts the table's columns.
 */
export function priceText(
  {
    rows,
    cells,
    estimated_cost,
    highest_cost,
    unpriced_cells,
    memory_hits,
    rough,
  },
  { selection = {}, budget, each, missing = [], columns },
) {
  if (!rows) return ["Nothing to run. " + nothing(selection)];
  const memory =
    memory_hits > 0 &&
    `${count(memory_hits, "cell")} ${memory_hits === 1 ? "comes" : "come"} free from company memory.`;
  const none =
    !(Number(each) > 0) &&
    "“Per cell” is the most that one answer may cost. It is $0, so paid answers will not run, and the run pauses at the first one.";
  if (estimated_cost === null)
    return [
      `The price is not known yet for ${unpriced_cells.toLocaleString("en-US")} of ${count(cells, "cell")} to check, in ${count(rows, "row")}.`,
      "Cells without a price can fail. Add the missing price or search key first.",
      missing.length > 0 &&
        `Saved keys with no price in OPENCLAY_PRICES: ${missing.join(", ")}.` +
          (missing.some((name) => name.includes("/MODEL/"))
            ? " MODEL stands for the model's name."
            : ""),
      none,
      memory,
    ].filter(Boolean);
  const cost = Number(estimated_cost);
  const shown = money(cost);
  const amount = shown.startsWith("<")
    ? `Less than ${shown.slice(1)}`
    : `${rough ? "Roughly" : "About"} ${shown}`;
  return [
    `${amount} for ${count(rows, "row")}, with ${count(cells, "cell")} to check.`,
    Number(highest_cost) > cost &&
      `It can reach ${money(Number(highest_cost))}. When the first service has no answer for a cell, the run asks the next one.`,
    cost > 0 && none,
    rough &&
      "This is a guess from your set prices, because this run uses an AI model that has not been paid for here before. The real cost can be higher.",
    // The estimate only knows the answers from before the run.
    columns > 1 &&
      "If a column runs only on some rows, the price can change, because answers found during the run can make more rows fit.",
    memory,
    cost > Number(budget)
      ? "This is more than the budget, so the run will probably pause."
      : !none &&
        cost / cells > Number(each) &&
        "“Per cell” is lower than what these cells cost on average, so the run will probably pause.",
    cost > 0 &&
      "A run can pause before the budget is reached, because each paid step first sets aside its highest possible cost. A step above “Per cell” pauses it too.",
  ].filter(Boolean);
}
