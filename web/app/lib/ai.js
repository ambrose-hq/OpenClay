/** What an AI column can give, in the words people see. */
export const KINDS = [
  ["text", "Write text"],
  ["category", "Pick a category"],
  ["score", "Give a score"],
  ["bool", "Answer yes or no"],
  ["list", "Make a list"],
];

/** An example that uses one of the table's own columns. */
export const example = (kind, column) =>
  ({
    text: `Write one friendly opening sentence for an email to {{${column}}}.`,
    category: `Which market does {{${column}}} sell to?`,
    score: `How well does {{${column}}} fit a tool for sales teams?`,
    bool: `Does {{${column}}} sell to other businesses?`,
    list: `List the products named in {{${column}}}.`,
  })[kind];

/** Turn a typed name such as "First line" into one the server accepts. */
export const columnName = (text) =>
  text
    .trim()
    .replace(/[^a-zA-Z0-9]+/g, "_")
    .replace(/^[^a-zA-Z]+|_+$/g, "")
    .slice(0, 63);

/** What the form shows for a saved column. Undefined when the form cannot show it. */
export function aiForm(saved) {
  const { value_type, choices, lowest, highest } = saved;
  const kind = choices
    ? "category"
    : { string: "text", number: "score", bool: "bool", list: "list" }[
        value_type
      ];
  if (!kind || (kind === "score" && (lowest == null || highest == null)))
    return;
  return {
    name: saved.name,
    kind,
    instruction: saved.instruction,
    choices: (choices || []).join("\n"),
    lowest: String(lowest ?? 0),
    highest: String(highest ?? 100),
    provider: saved.provider || "",
    model: saved.model || "",
  };
}

const lines = (text) => [
  ...new Map(
    text
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean)
      .map((line) => [line.toLowerCase(), line]),
  ).values(),
];

/** The columns a text names in double curly brackets. */
export const namesIn = (text) =>
  [...text.matchAll(/\{\{\s*([^{}]+?)\s*\}\}/g)].map((m) => m[1]);

/** Turn the form into a request. Throws a message to show the person. */
export function buildAi(form, columns) {
  const instruction = form.instruction.trim();
  const used = namesIn(instruction);
  if (!used.length)
    throw new Error(
      "Insert at least one column, so each row gets its own answer.",
    );
  const unknown = used.find((name) => !columns.includes(name));
  if (unknown) throw new Error(`There is no column called “${unknown}”.`);
  const body = {
    instruction,
    value_type:
      { text: "string", category: "string", score: "number" }[form.kind] ||
      form.kind,
  };
  if (form.kind === "category") {
    body.choices = lines(form.choices);
    if (body.choices.length < 2)
      throw new Error("Write at least two categories, one on each line.");
    if (body.choices.length > 50) throw new Error("Use 50 categories at most.");
  }
  if (form.kind === "score") {
    body.lowest = Number(form.lowest);
    body.highest = Number(form.highest);
    if (!(body.lowest < body.highest))
      throw new Error("The highest score must be above the lowest.");
  }
  if (form.provider) body.provider = form.provider;
  if (form.model.trim()) body.model = form.model.trim();
  return body;
}
