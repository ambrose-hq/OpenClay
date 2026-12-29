import { isPeople, peopleText } from "./people.js";

export function show(v) {
  if (typeof v === "string") return v;
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (isPeople(v)) return peopleText(v);
  // A list of plain values reads better as a sentence. Other items keep their details.
  if (Array.isArray(v) && v.length && v.every((x) => typeof x !== "object"))
    return v.join(", ");
  return JSON.stringify(v) ?? "—";
}
/** A field or column name as a heading: good_fit becomes Good fit. */
export function heading(name) {
  const words = name.replace(/_+/g, " ").trim() || name;
  // A capital inside the first word, as in iOS, is there on purpose.
  return /^\p{Ll}+(\P{L}|$)/u.test(words)
    ? words[0].toUpperCase() + words.slice(1)
    : words;
}
// A yes or no verdict, which the styles mark. Undefined for any other answer.
// A yes on weak proof is "weak", which the styles do not mark.
export const verdict = (column, value, weak) => {
  if (column.kind !== "reasoning" || typeof value !== "boolean") return;
  return value && weak ? "weak" : value;
};
/** Whether the checker rejected proof behind an answer in the table. */
export const isWeak = (row, column) =>
  !!row.weak?.includes(column.id) &&
  !["", null, undefined].includes(row.values[column.id]);
/** How many answers in each column rest on weak proof, by column id. */
export const weakCounts = ({ columns, rows }) =>
  Object.fromEntries(
    columns.map((c) => [c.id, rows.filter((row) => isWeak(row, c)).length]),
  );
/** Whether the checker rejected any of these quotes. */
export const rejected = (evidence) => evidence.some((e) => e.check?.flagged);
/** What the checker decided about a quote. Undefined when there is nothing to say. */
export function checkText({ url, check }) {
  if (!check) return /^https?:\/\//i.test(url) ? "Not checked" : undefined;
  if (!check.flagged) return "The checker accepted this quote";
  if (check.reason === "Invalid checker verdict")
    return "The checker gave no clear answer";
  return `The checker did not accept this quote: ${check.reason}`;
}
/**
 * The order of the table's cells, which its headings share. Answers come before
 * tags and notes, and on a phone they come straight after the first field.
 */
export function cellOrder({ fields, columns }, phone, notes) {
  const inputs = fields.map((field) => ({ key: "field " + field, field }));
  const answers = columns.map((column) => ({
    key: "column " + column.id,
    column,
  }));
  const at = phone ? 1 : inputs.length;
  return [
    ...inputs.slice(0, at),
    ...answers,
    ...inputs.slice(at),
    { key: "tags" },
    ...(notes ? [{ key: "note" }] : []),
  ];
}
/** A date and time in the reader's own format, without seconds. */
export const when = (date) =>
  new Date(date).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
export function money(v) {
  if (v == null) return "Unknown";
  const n = Number(v);
  if (n > 0 && n < 0.0001) return "<$0.0001";
  return "$" + n.toLocaleString("en-US", { maximumFractionDigits: 4 });
}
