import api from "./api.js";
import { money } from "./format.js";
import { failuresText } from "./reasons.js";

/** The server reads an empty list as "everything", so never send one. */
function chosen(selection) {
  if (Object.values(selection).some((v) => Array.isArray(v) && !v.length))
    throw new Error("Nothing is chosen, so nothing was started.");
  return selection;
}

/** Ask what a run on this selection would cost. It spends nothing. */
export const estimateRun = (base, selection) =>
  api(base + "/runs/estimate", chosen(selection));

/** Start a run on a table, or stop or resume its current one. */
export function controlRun(action, base, runId, limits, selection = {}) {
  if (action === "start")
    return api(base + "/runs", { ...limits, ...chosen(selection) });
  // Stopping takes no budgets. The server refuses an empty {}, so send no body.
  const body = action === "stop" ? undefined : limits;
  return api("/runs/" + runId + "/" + action, body, "POST");
}

/** A cell's last finished try. The answers still show without it. */
export const lastTry = (path) => api(`/v1${path}/last-try`).catch(() => null);

/** What "Update them" can spend. It starts at once, without a price. */
export function updateCost({ budget, cell_budget }) {
  if (!(Number(budget) > 0))
    return "Updating spends nothing, because your budget above is $0. Raise it for answers that cost money.";
  if (!(Number(cell_budget) > 0))
    return "Updating spends nothing, because “Per cell” above is $0. Raise it for answers that cost money.";
  return `Updating can spend up to ${money(budget)}, your budget above.`;
}

const STATUS = {
  running: "Running",
  completed: "Finished",
  paused: "Paused",
  stopped: "Stopped",
};
const PAUSED = {
  budget: "the budget ran out",
  "cell budget": "one answer could cost more than “Per cell” allows",
  "daily budget": "today's limit was reached. It goes on after midnight UTC",
  "monthly cap": "this month's limit was reached",
  "early stop": "too many of the first answers failed",
  "inputs changed; start a new run": "the list changed, so start a new run",
  "unconfirmed provider charge": "a supplier did not confirm a charge",
  "provider exceeded reservation": "a supplier charged more than expected",
};

/** One line on how a run is going. Only mentions problems when there are some. */
export function runText(run) {
  const why = run.status === "paused" && run.reason;
  const reasons = failuresText(run.failures, run.failed);
  const checked = run.done + run.skipped + run.failed + run.unsupported;
  return [
    STATUS[run.status] + (why ? ` because ${PAUSED[why] ?? why}` : ""),
    `${checked.toLocaleString()} of ${run.total.toLocaleString()} answers checked`,
    run.failed > 0 &&
      `${run.failed.toLocaleString()} failed${reasons && ": " + reasons}`,
    run.unsupported > 0 &&
      `${run.unsupported.toLocaleString()} missing a fact they need`,
    `${money(run.spent)} spent`,
    Number(run.reserved) > 0 && `${money(run.reserved)} set aside`,
  ]
    .filter(Boolean)
    .join(", ");
}
