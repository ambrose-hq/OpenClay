import api from "./api.js";
import { money } from "./format.js";

/** Start a run on a table, or stop or resume its current one. */
export function controlRun(action, base, runId, limits) {
  if (action === "start") return api(base + "/runs", limits);
  // Stopping takes no budgets. The server refuses an empty {}, so send no body.
  const body = action === "stop" ? undefined : limits;
  return api("/runs/" + runId + "/" + action, body, "POST");
}

const STATUS = {
  running: "Running",
  completed: "Finished",
  paused: "Paused",
  stopped: "Stopped",
};
const PAUSED = {
  budget: "the budget ran out",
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
  const checked = run.done + run.skipped + run.failed + run.unsupported;
  return [
    STATUS[run.status] + (why ? ` because ${PAUSED[why] ?? why}` : ""),
    `${checked.toLocaleString()} of ${run.total.toLocaleString()} answers checked`,
    run.failed > 0 && `${run.failed.toLocaleString()} failed`,
    run.unsupported > 0 &&
      `${run.unsupported.toLocaleString()} missing a fact they need`,
    `${money(run.spent)} spent`,
    Number(run.reserved) > 0 && `${money(run.reserved)} set aside`,
  ]
    .filter(Boolean)
    .join(", ");
}
