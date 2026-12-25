import { show } from "./format.js";

const count = (n, word = "row") =>
  `${n.toLocaleString("en-US")} ${word}${n === 1 ? "" : "s"}`;
const amount = (n) => n.toLocaleString("en-US", { maximumFractionDigits: 2 });
const either = (values) => values.map(show).join(" or ");

export const RULES = {
  eq: (v) => (v === true ? "is yes" : v === false ? "is no" : `is ${show(v)}`),
  ne: (v) =>
    v === true ? "is not yes" : v === false ? "is not no" : `is not ${show(v)}`,
  contains: (v) => `contains “${v}”`,
  gt: (v) => `is over ${show(v)}`,
  gte: (v) => `is ${show(v)} or more`,
  lt: (v) => `is under ${show(v)}`,
  lte: (v) => `is ${show(v)} or less`,
  in: (v) => `is ${either(v)}`,
  blank: () => "is empty",
  filled: () => "is not empty",
};
const MEASURES = {
  sum: "Total",
  average: "Average",
  min: "Lowest",
  max: "Highest",
};

/** Say in words how the question was read, so a wrong reading is easy to spot. */
export function reading({ filters, sort, by }) {
  const parts = filters.map((f) => `${f.column} ${RULES[f.op](f.value)}`);
  const text = parts.length ? parts.join(", and ") : "every row";
  return (
    text +
    (by ? `, split by ${by}` : "") +
    sort
      .map(
        (s, i) =>
          `${i ? ", then" : ", sorted by"} ${s.column}${s.direction === "desc" ? ", highest first" : ""}`,
      )
      .join("")
  );
}

/** The answer itself: a figure where there is one, and what it is. */
export function headline({ plan, matched, total, value, rows }) {
  const { answer, by, column } = plan;
  if (by) return { label: `${count(matched)} split by ${by}` };
  if (answer in MEASURES)
    return value == null
      ? { label: `No numbers in ${column} to work with` }
      : {
          figure: amount(value),
          label: `${MEASURES[answer]} ${column} of ${count(matched)}`,
        };
  if (answer === "list" && rows.length < matched)
    return { label: `First ${rows.length} of ${count(matched)}` };
  const share = total ? (matched / total) * 100 : 0;
  const percent =
    share > 0 && share < 0.1
      ? "under 0.1%"
      : `${amount(Math.round(share * 10) / 10)}%`;
  return {
    figure: matched.toLocaleString("en-US"),
    label:
      matched === total
        ? `${total === 1 ? "row" : "rows"} in this table`
        : `of ${count(total)}, ${percent}`,
  };
}

/** Everything that could make the answer incomplete. */
export function notes({ plan, gaps, partial, weak, read, matched }) {
  const asked = (column) =>
    plan.by === column ||
    plan.filters.some((f) => f.column === column && f.op === "blank");
  return [
    ...gaps
      .filter((g) => !asked(g.column))
      .map(
        (g) =>
          `${count(g.rows)} ${g.rows === 1 ? "has" : "have"} no usable ${g.column}, so the answer may miss ${g.rows === 1 ? "it" : "them"}.`,
      ),
    ...partial.map(
      (column) =>
        `${column} has too many different values to check them all, so another spelling could be missed.`,
    ),
    ...(weak
      ? [
          `${count(weak)} here ${weak === 1 ? "rests" : "rest"} on weak proof. Open the answer to check it.`,
        ]
      : []),
    ...(read && read < matched
      ? [`Written from the first ${read} of ${count(matched)}.`]
      : []),
  ];
}

/** Questions to start with, using this table's own columns. */
export function ideas({ columns, fields }) {
  const number = columns.find((c) => !c.hidden && c.value_type === "number");
  const verdict = columns.find((c) => !c.hidden && c.value_type === "bool");
  const last = columns.filter((c) => !c.hidden).at(-1)?.name || fields.at(-1);
  return [
    number && `Which 10 have the highest ${number.name}?`,
    number && `What is the average ${number.name}?`,
    verdict && `How many are ${verdict.name}?`,
    `Which ones have no ${last}?`,
  ]
    .filter(Boolean)
    .slice(0, 3);
}
