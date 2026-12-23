import api from "./api.js";

/** Start a run on a table, or stop or resume its current one. */
export function controlRun(action, base, runId, limits) {
  if (action === "start") return api(base + "/runs", limits);
  // Stopping takes no budgets. The server refuses an empty {}, so send no body.
  const body = action === "stop" ? undefined : limits;
  return api("/runs/" + runId + "/" + action, body, "POST");
}
