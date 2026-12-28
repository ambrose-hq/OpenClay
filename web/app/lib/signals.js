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

const MOST = 5;
const some = (names, joint = ", ") =>
  names.slice(0, MOST).join(joint) +
  (names.length > MOST ? ` and ${names.length - MOST} more` : "");

/** Both sides of a list, from what left it and what is new in it. */
const sides = (gone, added, joint) => ({
  was: some(gone, joint),
  is: added.length
    ? (gone.length ? "" : "New: ") + some(added, joint)
    : gone.length
      ? "No longer in the list"
      : "",
});

const CHECKED = {
  valid: "address works",
  invalid: "address does not work",
  risky: "address may work",
  unknown: "address could not be checked",
};
/** What an alert can say about a person besides the name. */
const FACTS = [
  (p) => p.title || "no job title",
  (p) => (p.company ? "at " + p.company : "company not known"),
  (p) => p.email || "no address",
  (p) =>
    p.email_status
      ? CHECKED[p.email_status] || "address " + p.email_status
      : "address not checked",
  (p) => p.mobile || "no mobile number",
];

// Every person comes from one of these. Other lists can hold names too.
const isPeople = (list) =>
  list.length > 0 &&
  list.every(
    (p) =>
      typeof p?.name === "string" && ["hunter", "apollo"].includes(p.source),
  );

/** Who left, who is new, and what differs for the ones who stayed. */
function peopleChange(old, now) {
  const [before, after] = [old, now].map(
    (list) => new Map(list.map((p) => [p.name.trim().toLowerCase(), p])),
  );
  // Two people with one name cannot be told apart.
  if (before.size < old.length || after.size < now.length) return;
  const job = (p) => [p.name, p.title].filter(Boolean).join(", ");
  const only = (these, others) =>
    [...these].filter(([name]) => !others.has(name)).map(([, p]) => job(p));
  const [gone, added] = [only(before, after), only(after, before)];
  for (const [name, p] of before) {
    const q = after.get(name);
    const facts = q ? FACTS.filter((fact) => fact(p) !== fact(q)) : [];
    if (!facts.length) continue;
    gone.push([p.name, ...facts.map((fact) => fact(p))].join(", "));
    added.push([q.name, ...facts.map((fact) => fact(q))].join(", "));
  }
  return sides(gone, added, "; ");
}

/** What an answer was and is now, in words. */
function answers(old, now) {
  const [before, after] = [old ?? [], now ?? []];
  if (Array.isArray(before) && Array.isArray(after)) {
    if (isPeople([...before, ...after])) return peopleChange(before, after);
    const both = [...before, ...after];
    // In a long list nobody finds the one item that differs.
    if (
      Math.max(before.length, after.length) > MOST &&
      both.every((v) => typeof v !== "object")
    )
      return sides(
        before.filter((v) => !after.includes(v)).map(show),
        after.filter((v) => !before.includes(v)).map(show),
      );
  }
  return {
    was: old == null ? "" : show(old),
    is: now == null ? "No answer now" : show(now),
  };
}

const plain = (text) => text.trim().replace(/\s+/g, " ");

/** What an alert is about, what it was and what it is now. */
export function change({ signal, old, new: now }, column) {
  if (!PEOPLE.includes(signal)) {
    const text = answers(old, now);
    // Something did change, so never show the same text twice.
    return !text || plain(text.was) === plain(text.is)
      ? { about: column, was: "", is: "Details changed" }
      : { about: column, ...text };
  }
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
