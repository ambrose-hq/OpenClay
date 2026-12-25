import { show } from "./format.js";

export const SIGNALS = {
  funding: "Funding",
  hiring: "Hiring",
  news: "News",
  job_change: "Job change",
  new_hire: "New hire",
  promotion: "Promotion",
  question: "Your question",
};
const PEOPLE = ["job_change", "new_hire", "promotion"];

/** A short column name for a question, which no other column has. */
export function columnName(question, taken) {
  const words = question.toLowerCase().match(/[a-z0-9]+/g) ?? [];
  const small =
    /^(has|have|is|are|was|were|did|does|do|the|this|that|these|company|they|it|its|a|an|any|been|in|of|to|for|on)$/;
  const useful = words.filter((w) => !small.test(w)).slice(0, 4);
  let name = useful
    .join("_")
    .replace(/^[^a-z]+/, "")
    .slice(0, 50);
  if (!name) name = "question";
  const used = new Set(taken.map((t) => t.toLowerCase()));
  for (let i = 2, start = name; used.has(name); i++) name = `${start}_${i}`;
  return name;
}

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
  if (!PEOPLE.includes(signal))
    return { about: column, was: old == null ? "" : show(old), is: show(now) };
  if (signal === "new_hire")
    return { about: now?.name || column, was: "", is: now?.title ?? "Unknown" };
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
