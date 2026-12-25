import { heading } from "./format.js";
import { CHECKS, readCondition } from "./links.js";

const NAMES = /\{\{\s*([^{}]+?)\s*\}\}/g;

/** Say in words which rows a column runs on. Undefined when it runs on all. */
export function onlyWhen(formula) {
  if (!formula) return;
  const simple = readCondition(formula);
  if (!simple) return formula.replace(NAMES, "$1");
  const label = CHECKS.find(([check]) => check === simple.check)[1];
  return `${heading(simple.field)} ${label} ${simple.value}`.trim();
}

/** What a column works from, and which other columns it waits for. */
function step(column, byName) {
  const others = (names) =>
    [...new Set(names)].filter((n) => byName.has(n) && n !== column.name);
  const reads = others(column.reads);
  const asked = [...(column.run_if || "").matchAll(NAMES)].map(([, n]) => n);
  return {
    id: column.id,
    column,
    fields: column.reads.filter((n) => !byName.has(n)),
    after: [
      ...reads.map((name) => ({ id: byName.get(name).id, name })),
      ...others(asked)
        .filter((n) => !reads.includes(n))
        .map((name) => ({ id: byName.get(name).id, name, condition: true })),
    ],
  };
}

/**
 * Lay a table's columns out as steps. Each one stands on a level after everything
 * it waits for: the columns it works from, and those its condition looks at.
 * A link that skips a level gets a gap there, so that it passes no other step.
 */
export function layout(columns) {
  const byName = new Map(columns.map((c) => [c.name, c]));
  const steps = columns.map((c) => step(c, byName));
  const level = new Map();
  while (level.size < steps.length) {
    const left = steps.filter((s) => !level.has(s.id));
    const ready = left.filter((s) => s.after.every((a) => level.has(a.id)));
    // Columns can never wait for each other, but a drawing must not hang if they did.
    const now = (ready.length ? ready : left).map((s) => [
      s.id,
      1 + Math.max(-1, ...s.after.map((a) => level.get(a.id) ?? -1)),
    ]);
    for (const [id, at] of now) level.set(id, at);
  }
  const levels = [];
  for (const s of steps) (levels[level.get(s.id)] ??= []).push(s);

  const links = steps.flatMap((s) =>
    (s.after.length ? s.after : [{ id: "rows" }]).map((a) => {
      const through = [];
      const from = level.get(a.id) ?? -1;
      for (let at = from + 1; at < level.get(s.id); at++) {
        // Links of one kind from the same step share their gaps.
        const id = `${a.id}-${at}-${a.condition ? "if" : "use"}`;
        if (!levels[at].some((other) => other.id === id))
          levels[at].push({ id, gap: true, after: [through.at(-1) ?? a] });
        through.push({ id });
      }
      return {
        from: a.id,
        to: s.id,
        condition: a.condition,
        through: through.map((t) => t.id),
      };
    }),
  );

  // Next to what they come after, so that few lines cross.
  const place = new Map();
  for (const items of levels) {
    const middle = ({ after }) =>
      after.length
        ? after.reduce((sum, a) => sum + (place.get(a.id) ?? 0), 0) /
          after.length
        : 0;
    items.sort((a, b) => middle(a) - middle(b));
    items.forEach((s, i) => place.set(s.id, (i + 0.5) / items.length));
  }
  return { levels, links };
}

const named = (ids, columns) =>
  columns
    .filter((c) => ids.includes(c.id))
    .map((c) => heading(c.name))
    .join(", ");

/** What starts this table's work, besides a person. */
export function starts(automatic, schedule, columns) {
  const some = (ids) => (ids?.length ? ` for ${named(ids, columns)}` : "");
  return [
    automatic?.column_ids && `New rows start it${some(automatic.column_ids)}.`,
    schedule &&
      `Checked again every ${schedule.frequency === "daily" ? "day" : "week"}${some(schedule.column_ids)}.`,
  ].filter(Boolean);
}
