/** Columns that hold people with email addresses. Only their answers show it. */
export const contactColumns = (table) =>
  table.columns.filter(
    (c) =>
      c.value_type === "list" &&
      table.rows.some((row) => row.values[c.id]?.[0]?.email),
  );

/** Yes or no columns, which can choose rows. */
export const yesNoColumns = (table) =>
  table.columns.filter((c) => c.value_type === "bool");

/**
 * Row ids for a choice: "all", "tag:<segment>", "yes:<column id>", or
 * "weak:<column id>" for a yes that rests on proof the checker rejected.
 */
export function chooseRows(table, choice, left = []) {
  const at = choice.indexOf(":");
  const [kind, value] = [choice.slice(0, at), choice.slice(at + 1)];
  return table.rows
    .filter(
      (row) =>
        !left.includes(row.id) &&
        (choice === "all" ||
          (kind === "tag" && row.tags.includes(value)) ||
          (kind === (row.weak.includes(Number(value)) ? "weak" : "yes") &&
            row.values[value] === true)),
    )
    .map((row) => row.id);
}

/** Group left out rows by reason, the most common reason first. */
export function byReason(skipped) {
  const groups = Map.groupBy(skipped, (s) => s.reason);
  return [...groups].sort((a, b) => b[1].length - a[1].length);
}

/** How long a batch takes at one email a minute and `limit` a day. */
export function pace(count, limit) {
  const days = Math.ceil(count / limit);
  if (days > 1) return `about ${days} days`;
  return count === 1 ? "about a minute" : `about ${count} minutes`;
}

const RULES = [
  ["yes", () => "new == True and old != True"],
  ["no", () => "new == False and old != False"],
  ["above", (n) => `old <= ${n} and new > ${n}`],
  ["below", (n) => `old >= ${n} and new < ${n}`],
];

/** The alert formula for a choice. `text` is its number or written formula. */
export function alertRule(kind, text = "") {
  if (kind === "any") return null;
  if (kind === "formula") return text.trim();
  return RULES.find(([name]) => name === kind)[1](Number(text));
}

/** Turn a saved alert formula back into the choice that made it. */
export function readRule(formula) {
  if (!formula) return { kind: "any", text: "" };
  const number = formula.match(/ (-?[\d.]+)$/)?.[1] ?? "";
  const rule = RULES.find(([, write]) => write(number) === formula);
  return rule
    ? { kind: rule[0], text: number }
    : { kind: "formula", text: formula };
}

export const days = (n) => (n === 1 ? "1 day" : n + " days");
