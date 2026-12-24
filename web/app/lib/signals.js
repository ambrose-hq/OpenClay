import { show } from "./format.js";

export const SIGNALS = {
  funding: "Funding",
  hiring: "Hiring",
  news: "News",
  job_change: "Job change",
};

/** Watches that still make sense for the chosen columns. None chosen means all. */
export function watching(watches, table, chosen) {
  return table.columns
    .filter(
      (c) =>
        (!chosen.length || chosen.includes(c.id)) &&
        c.signals?.includes(watches[c.id]),
    )
    .map((c) => ({ column_id: c.id, kind: watches[c.id] }));
}

/** What an alert is about, what it was and what it is now. */
export function change({ signal, old, new: now }, column) {
  if (signal !== "job_change")
    return { about: column, was: show(old), is: show(now) };
  const moved = old?.company !== now?.company;
  const job = (person) =>
    person ? person.title + (moved ? ` at ${person.company}` : "") : "Unknown";
  return {
    about: now?.name || old?.name || column,
    was: job(old),
    is: job(now),
  };
}

/** A calendar date, which must not shift with the reader's time zone. */
export const day = (date) =>
  new Date(date + "T00:00:00Z").toLocaleDateString(undefined, {
    dateStyle: "medium",
    timeZone: "UTC",
  });
