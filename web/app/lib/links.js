import { columnName } from "./ai.js";

/**
 * Which name each field arrives under, as the server expects it.
 * `names` holds the incoming name of every field. A blank one is not sent.
 */
export function receiving(names, keyField) {
  const used = Object.entries(names)
    .map(([field, name]) => [name.trim(), field])
    .filter(([name]) => name);
  if (!names[keyField]?.trim())
    throw new Error(`Fill in a name for ${keyField}. It tells rows apart.`);
  const seen = new Set();
  for (const [name] of used) {
    if (seen.has(name))
      throw new Error(
        `Two fields arrive as “${name}”. Give each its own name.`,
      );
    seen.add(name);
  }
  return Object.fromEntries(used);
}

/** A command that sends one row, to try the address with. */
export function example(origin, path, token, mapping) {
  const row = Object.fromEntries(
    Object.entries(mapping).map(([name, field]) => [name, `Your ${field}`]),
  );
  return [
    `curl -X POST ${origin}/api${path}`,
    `-H "Authorization: Bearer ${token}"`,
    `-H "Content-Type: application/json"`,
    // A quote inside single quotes has to be written this way in a shell.
    `-d '${JSON.stringify(row).replaceAll("'", "'\\''")}'`,
  ].join(" \\\n  ");
}

/** The parts of the items in a list column. "$" stands for a plain value. */
export function itemParts(rows, columnId) {
  const parts = new Set();
  for (const row of rows) {
    const list = row.values[columnId];
    if (!Array.isArray(list)) continue;
    for (const item of list)
      if (item && typeof item === "object" && !Array.isArray(item))
        for (const [name, value] of Object.entries(item)) {
          // A list inside an item has no single value to put in a field.
          if (value === null || typeof value !== "object") parts.add(name);
        }
      else if (item !== null && typeof item !== "object") parts.add("$");
  }
  return [...parts];
}

const picked = (all) =>
  Object.fromEntries(
    Object.entries(all)
      .map(([from, to]) => [from, to.trim()])
      .filter(([, to]) => to),
  );

/** Turn the form that sends a list into a request. Throws a message to show. */
export function sending({
  columnId,
  target,
  name,
  items,
  parents,
  key,
  match,
}) {
  const item_fields = picked(items);
  const parent_fields = picked(parents);
  const fields = [
    ...Object.values(item_fields),
    ...Object.values(parent_fields),
  ];
  if (!Object.keys(item_fields).length)
    throw new Error("Choose at least one part of the list to copy.");
  const twice = fields.find((field, i) => fields.indexOf(field) !== i);
  if (twice) throw new Error(`Two values go to “${twice}”. Choose only one.`);
  if (!fields.includes(key))
    throw new Error(
      target
        ? `Fill in ${key}. That table tells its rows apart by it.`
        : "Choose which field tells the rows apart.",
    );
  return {
    column_id: columnId,
    item_fields,
    parent_fields,
    ...(target
      ? { target_table_id: target }
      : { new_table_name: name.trim(), row_key_field: key, key_type: match }),
  };
}

const many = (n, one, more) =>
  `${n.toLocaleString("en-US")} ${n === 1 ? one : more}`;

/** What happened to the items of a list. */
export function sent({ inserted, duplicates, invalid }) {
  return [
    `${many(inserted, "row", "rows")} added.`,
    duplicates && `${many(duplicates, "was", "were")} there already.`,
    invalid &&
      `${many(invalid, "was", "were")} left out, because the value that tells rows apart is missing or not usable.`,
  ]
    .filter(Boolean)
    .join(" ");
}

/** Turn the form for a value from another table into a request. */
export function lookup({ name, local, source, match, mode, value }) {
  const safe = columnName(name);
  if (!safe) throw new Error("Start the column name with a letter.");
  return {
    name: safe,
    local_field: local,
    source_table_id: source,
    match_field: match,
    mode,
    ...(mode === "first" && { value_field: value }),
  };
}

/** Ways to say when a column runs, and whether each needs a value. */
export const CHECKS = [
  ["filled", "is filled in"],
  ["blank", "is blank"],
  ["yes", "is yes", "bool"],
  ["no", "is no", "bool"],
  ["is", "is", "text"],
  ["not", "is not", "text"],
  ["contains", "contains", "text"],
  ["above", "is above", "number"],
  ["below", "is below", "number"],
];

/** The formula behind a condition from the form. Throws a message to show. */
export function condition({ field, check, value = "" }) {
  const text = value.trim();
  const kind = CHECKS.find(([name]) => name === check)[2];
  const column = `{{${field}}}`;
  if (kind === "number") {
    const number = Number(text.replaceAll(",", ""));
    if (!text || !Number.isFinite(number)) throw new Error("Write a number.");
    return `${column} ${check === "above" ? ">" : "<"} ${number}`;
  }
  if (kind === "text") {
    if (!text) throw new Error("Write what to compare it with.");
    if (/[{}\\]/.test(text))
      throw new Error("Leave out curly brackets and backslashes.");
    const quoted = JSON.stringify(text);
    if (check === "contains") return `CONTAINS(${column}, ${quoted})`;
    return `${column} ${check === "is" ? "==" : "!="} ${quoted}`;
  }
  return (
    column +
    { filled: ' != ""', blank: ' == ""', yes: " == true", no: " == false" }[
      check
    ]
  );
}

/** What the form shows for a saved formula. Undefined when it cannot show it. */
export function readCondition(formula) {
  const field = formula.match(/\{\{([^{}]+)\}\}/)?.[1];
  const value =
    formula.match(/"((?:[^"\\]|\\")+)"\)?$/)?.[1].replaceAll('\\"', '"') ??
    formula.match(/ [<>] (\S+)$/)?.[1] ??
    "";
  for (const [check, , kind] of field ? CHECKS : []) {
    const found = { field, check, value: kind && kind !== "bool" ? value : "" };
    try {
      if (condition(found) === formula) return found;
    } catch {
      // This check needs a value that the formula does not have.
    }
  }
}
