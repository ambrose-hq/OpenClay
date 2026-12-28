const NAME = /^[a-zA-Z][a-zA-Z0-9_]{0,62}$/;
const HELP =
  "This formula could not be read. Write it like employees >= 200. You can use >=, <=, >, <, ==, and, or, not.";
const QUOTED = /"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'/g;
const WORDS = ["and", "or", "not", "in", "True", "False", "None"];

const CAPITALS = { true: "True", false: "False", none: "None", null: "None" };

const same = (a, b) => a.toLowerCase() === b.toLowerCase();

/** The names a formula reads, without quoted text, comments or numbers. */
function names(formula) {
  const found = formula
    .replace(QUOTED, " ")
    .replace(/#.*/g, " ")
    .match(/\d[\w.]*|[\p{L}_][\p{L}\p{M}\p{N}_]*/gu);
  return (found || []).filter((n) => !/^\d/.test(n) && !WORDS.includes(n));
}

function badName(name, table) {
  if (/^[a-zA-Z][a-zA-Z0-9_]*$/.test(name))
    return "Use 63 characters or fewer in the column name.";
  const idea = name
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replace(/[^a-zA-Z0-9]+/g, "_")
    .replace(/^[^a-zA-Z]+|_+$/g, "")
    .slice(0, 63);
  const taken = [
    ...WORDS,
    ...table.fields,
    ...table.columns.map((c) => c.name),
  ];
  return (
    "Use only letters, numbers and _ in the column name, starting with a letter." +
    (idea && !taken.includes(idea) ? ` Try “${idea}”.` : "")
  );
}

function badEntry(entry) {
  return (
    (entry
      ? `“${entry}” in “Fact columns” is not a column name.`
      : "“Fact columns” has an empty entry.") +
    " Enter names of columns in this table, separated by commas."
  );
}

function badReference(message, table, sent) {
  const { formula, name: own } = sent;
  const used = formula ? names(formula) : sent.depends_on || [];
  if (formula && !used.length)
    return "This formula needs at least one column. Write it like employees >= 200.";
  const columns = table.columns.map((c) => c.name).filter((c) => c !== own);
  const wrong = used.find((n) => !columns.includes(n));
  if (!wrong) return message;
  const column = columns.find((c) => same(c, wrong));
  if (column) return `Did you mean “${column}”?`;
  const field = table.fields.find((f) => same(f, wrong));
  if (field)
    return `“${field}” is an imported field, and ${formula ? "formulas can only read columns" : "only columns can be used here"}. Add a Research column that uses it, then use that column's name here.`;
  if (same(wrong, own))
    return `“${own}” is this column's own name, and a ${formula ? "formula cannot use its own column" : "column cannot use itself"}.`;
  const word = Object.keys(CAPITALS).find((w) => same(w, wrong));
  if (formula && word) return `Write ${CAPITALS[word]}, not ${wrong}.`;
  return (
    `There is no column called “${wrong}”.` +
    (formula ? " If it is text, put it in quotes." : "")
  );
}

/**
 * Say in plain words why the server refused, given what the form sent.
 * Messages without a clearer version are returned as they are.
 */
export function explain(message, table, sent) {
  if (message === "Preview stale or already applied")
    return "This preview is out of date or already applied. Preview the change again.";
  if (message === "Empty selection or missing facts. Refresh first")
    return "No rows match that segment, or some facts are missing. Capital letters matter in segment names.";
  if (message === "Table already running")
    return "Another run was going on this table, so yours did not start. Try again when it ends.";
  if (message === "Missing provider credential")
    return "A service this needs has no key yet. Save one on the Keys page first.";
  if (!table || !sent) return message;
  if (message.startsWith("String should match pattern '^[a-zA-Z]")) {
    if (!NAME.test(sent.name)) return badName(sent.name, table);
    const entry = sent.depends_on?.find((n) => !NAME.test(n));
    return entry === undefined ? message : badEntry(entry);
  }
  if (message === "Reference existing fact columns by name")
    return badReference(message, table, sent);
  if (
    sent.formula &&
    (message === "Invalid formula" ||
      message === "Use comparisons, lists, and, or and not")
  ) {
    const unquoted = sent.formula.replace(QUOTED, " ");
    // Commas inside lists are fine.
    const rest = unquoted.replace(/(\[|\bin\s*\()[^\])]*[\])]/g, " ");
    return (
      HELP +
      (/\b\d{1,3},\d{3}\b/.test(rest) ? " Write numbers without commas." : "") +
      (/[“”‘’]/.test(unquoted) ? ' Use straight quotes, like "this".' : "")
    );
  }
  return message;
}
