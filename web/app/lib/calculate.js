import { columnName } from "./ai.js";

export const RESULTS = [
  ["number", "A number"],
  ["string", "Text"],
  ["bool", "Yes or no"],
];

/** What a formula can do, with an example of each. */
export const EXAMPLES = [
  [
    "Give points",
    'IF({{staff}} > 100, 40, 0) + IF({{country}} == "US", 30, 0)',
  ],
  ["Put into bands", 'IF({{staff}} >= 1000, "Large", "Small")'],
  ["Use a fallback when blank", "FIRST({{staff}}, 0)"],
  ["Join text", '"Hi {{first name}} at {{company}}"'],
  ["Take part of a text", 'SPLIT({{email}}, "@", -1)'],
  ["Look for words", 'CONTAINS({{about}}, "bank", "finance")'],
  ["Round a number", "ROUND({{raised}} / {{staff}}, 2)"],
];

/** Turn the form into a request. Throws a message to show the person. */
export function buildCalculation({ formula, value_type }, columns) {
  const used = [...formula.matchAll(/\{\{\s*([^{}]+?)\s*\}\}/g)].map(
    (m) => m[1],
  );
  if (!used.length)
    throw new Error("Insert at least one column in the formula.");
  const unknown = used.find((name) => !columns.includes(name));
  if (unknown) throw new Error(`There is no column called “${unknown}”.`);
  return { formula: formula.trim(), value_type };
}

export function named(body, name) {
  const safe = columnName(name);
  if (!safe) throw new Error("Start the column name with a letter.");
  return { ...body, name: safe };
}
