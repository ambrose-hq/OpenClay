const SOURCES = {
  input: "From an imported field",
  web: "Researched on the web",
  pdl: "From People Data Labs",
  apollo: "From Apollo",
  hunter: "From Hunter",
  reoon: "Email check",
  contacts: "Finds people",
  http: "From another web service",
  ai: "Written by AI",
  calculated: "Calculated",
  lookup: "From another table",
};

/** Say in a few words where a column's answers come from. */
export function describe({ source, definition }) {
  if (definition?.waterfall?.length > 1) return "Tries several sources";
  if (source === "answer") return `One answer from ${definition.column}`;
  if (SOURCES[source]) return SOURCES[source];
  if (definition?.formula) return "Yes or no, by formula";
  return definition?.prompt ? "Yes or no, judged by AI" : "Older column";
}

/** Which form can change what a column does, if any. */
export function formFor({ kind, source, definition }) {
  if (!definition || source === "contacts") return;
  if (["answer", "lookup"].includes(source)) return;
  if (["ai", "http", "calculated"].includes(source)) return source;
  if (source === "web" && !definition.waterfall) return "web";
  return kind === "reasoning" ? "rule" : "research";
}

/** Turn an edited research question or rule into the request the server expects. */
export function changed(definition, form) {
  const body = { ...definition, ...form };
  if (form.checker === false)
    for (const key of ["checker", "checker_model", "checker_provider"])
      delete body[key];
  if (form.params)
    body.params = Object.fromEntries(
      Object.entries(definition.params).map(([name, was]) => {
        const now = form.params[name];
        if (typeof was !== "number") return [name, now];
        if (!String(now).trim() || !Number.isFinite(Number(now)))
          throw new Error(`Write a number for ${name}.`);
        return [name, Number(now)];
      }),
    );
  if (body.depends_on && !body.formula && !body.depends_on.length)
    throw new Error("Choose at least one column to judge from.");
  return body;
}

/** Which other forms on a column's page have changes. They go by their headings. */
export const stillToSave = (forms) =>
  forms.length
    ? `Not saved yet: ${new Intl.ListFormat("en").format(forms.map((f) => `“${f}”`))}. Your changes are still here.`
    : "";

/** Why a column cannot be deleted yet. Undefined when nothing uses it. */
export function usedBy({ columns, views, scheduled, auto_run, lookups = [] }) {
  const users = [
    ...columns,
    ...views.map((name) => `the saved view “${name}”`),
    ...(scheduled ? ["the schedule"] : []),
    ...(auto_run ? ["automatic runs"] : []),
    ...lookups.map((l) => `${l.column_name} in the table “${l.table_name}”`),
  ];
  if (users.length)
    return `Used by ${new Intl.ListFormat("en").format(users)}. Change or remove that first.`;
}

/** A row's name for people: its first filled field. */
export const rowName = (row, fields) =>
  fields.map((f) => row.inputs[f]).find((v) => String(v ?? "").trim()) ||
  "Row " + row.id;

/** Rows whose imported values contain the text. */
export function findRows(rows, text) {
  const wanted = text.trim().toLowerCase();
  if (!wanted) return rows;
  return rows.filter((row) =>
    Object.values(row.inputs).some((v) =>
      String(v ?? "")
        .toLowerCase()
        .includes(wanted),
    ),
  );
}

/** Only the values a person changed. */
export const edits = (row, form) =>
  Object.fromEntries(
    Object.entries(form).filter(([f, v]) => v !== String(row.inputs[f] ?? "")),
  );

const quote = (value) => `"${String(value ?? "").replace(/"/g, '""')}"`;

/** One new row as the import the server already understands. */
export function newRow(fields, key_field, form) {
  if (!form[key_field]?.trim()) throw new Error(`Fill in ${key_field}.`);
  return {
    csv_text: [fields, fields.map((f) => form[f])]
      .map((line) => line.map(quote).join(",") + "\n")
      .join(""),
    mapping: Object.fromEntries(fields.map((f) => [f, f])),
    row_key_field: key_field,
  };
}
