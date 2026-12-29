import { PROVIDERS } from "./providers.js";

const SERVICES = new Map([
  ...Object.values(PROVIDERS).flatMap(Object.entries),
  ["apollo", "Apollo"],
  ["hunter", "Hunter"],
  ["search", "the web search"],
  ["http", "the column's web service"],
]);
// Its key belongs to the column, so it is not on the Keys page.
const IN_COLUMN =
  "under “Columns” on the Grid, with “Edit” next to this column. Only a workspace owner can open it.";
const MODELS = Object.keys(PROVIDERS["AI model"]);
/** Services that can be used, but that the Keys page does not offer. */
const unlisted = (id) => ["apollo", "hunter"].includes(id);
const throughAPI = (name, verb) =>
  `The Keys page does not offer ${name}, so a workspace owner has to ${verb} the key through the API.`;

function noKey(name, id) {
  if (id === "search")
    return {
      clause: "no web search key is saved",
      next: "Add Serper or You.com under Keys.",
    };
  if (id === "http")
    return {
      clause: `no key is saved for ${name}`,
      next: `Add it ${IN_COLUMN}`,
    };
  return {
    clause: `no ${name} key is saved`,
    next: unlisted(id) ? throughAPI(name, "add") : "Add it under Keys.",
  };
}

/** The causes that name a service, as in "no_key:openai". */
const CAUSES = new Map([
  ["no_key", noKey],
  [
    "key_refused",
    (name, id) => ({
      clause: `${name} did not accept the key`,
      next:
        id === "http"
          ? `Check it ${IN_COLUMN}`
          : unlisted(id)
            ? throughAPI(name, "replace")
            : "Check it under Keys.",
    }),
  ],
  [
    "refused",
    (name, id) => ({
      clause: `${name} refused the request`,
      next:
        id === "http"
          ? `Check the key and the request ${IN_COLUMN}`
          : unlisted(id)
            ? `Check your account with ${name}, and the key saved for it.`
            : `Check the key under Keys, and your account with ${name}.`,
    }),
  ],
  [
    "no_credit",
    (name) => ({
      clause: `${name} reported no credit left or a spending limit`,
      next: "Check your account there, then run this again.",
    }),
  ],
  [
    "too_many",
    (name) => ({
      clause: `${name} reported too many requests`,
      next: "Wait a little, then run this again.",
    }),
  ],
  [
    "limit",
    (name) => ({
      clause: `${name} reported no credit left or too many requests`,
      next: "Its reply does not say which. Check your credit there, or wait a little and run this again.",
    }),
  ],
  [
    "no_price",
    (name, id) => ({
      clause: `a price is missing for ${name}`,
      next:
        (MODELS.includes(id) ? "Each AI model needs its own price. " : "") +
        "The person who runs the server has to set it in OPENCLAY_PRICES.",
    }),
  ],
  [
    "no_answer",
    // The service can have answered, and the reply got lost on the way.
    (name, id) => ({
      clause: `no usable answer came from ${name}`,
      next:
        "Running this again can help." +
        (id === "http"
          ? ` If it keeps failing, check the request ${IN_COLUMN}`
          : MODELS.includes(id)
            ? " If it keeps failing, check the AI model this column uses."
            : ""),
    }),
  ],
]);
// `cell` replaces the clause where one cell is described, not a whole run.
const WHOLE = new Map([
  ["page", { clause: "none of the pages found could be read" }],
  [
    "conflicting segment rules",
    {
      clause: "a row's tags fit two different segment rules",
      cell: "this row's tags fit two different segment rules",
      next: "Keep only one of those tags on the row, then run this again.",
    },
  ],
]);
const OTHER = { clause: "something went wrong" };

/** A code this page does not know reads as "something went wrong", never as itself. */
function read(code) {
  if (WHOLE.has(code)) return WHOLE.get(code);
  const [cause, id, more] = String(code).split(":");
  if (more !== undefined || !CAUSES.has(cause) || !SERVICES.has(id))
    return OTHER;
  return CAUSES.get(cause)(SERVICES.get(id), id);
}

const sentences = (first, next) =>
  [first[0].toUpperCase() + first.slice(1) + ".", next]
    .filter(Boolean)
    .join(" ");

/** Why an answer failed, short enough for the line about a run. */
export const reasonClause = (code) => read(code).clause;

/** Why an answer failed, and what to do next. */
export function reasonText(code) {
  const why = read(code);
  if (why === OTHER) return "Something went wrong with this answer.";
  return sentences(why.cell ?? why.clause, why.next);
}

const MOST = 3;

/**
 * Why answers in a run failed, most common first. `failed` counts all of them,
 * because the ones from before reasons were saved have none.
 */
export function failuresText(failures, failed) {
  // Different codes can read the same.
  const counts = new Map();
  for (const [code, n] of Object.entries(failures ?? {})) {
    const clause = reasonClause(code);
    if (n > 0) counts.set(clause, (counts.get(clause) ?? 0) + n);
  }
  // Ties go by their words, so the line does not jump while a run goes on.
  const all = [...counts].sort(
    ([a, m], [b, n]) => n - m || (a < b ? -1 : a > b ? 1 : 0),
  );
  if (all.length === 1 && all[0][1] === failed) return all[0][0];
  const rest = all.slice(MOST).reduce((sum, [, n]) => sum + n, 0);
  return [...all.slice(0, MOST), ...(rest ? [["something else", rest]] : [])]
    .map(([clause, n]) => `${clause} (${n.toLocaleString()})`)
    .join(", ");
}

/**
 * What a cell says about its last try, or nothing. When an older answer is still
 * shown (`answered`), the words must not sound as if that answer is wrong.
 */
export function lastTryText(last, answered) {
  if (!last?.reason || !["failed", "unsupported"].includes(last.status))
    return "";
  if (!answered) return reasonText(last.reason);
  const { clause, cell = clause, next } = read(last.reason);
  const what = last.status === "failed" ? "failed" : "found no answer";
  return sentences(`the last try ${what}: ${cell}`, next);
}
