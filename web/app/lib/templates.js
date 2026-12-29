/** What a template reads, as a question. Others show the name of the field. */
const FIELDS = { domain: "Which field has the company website?" };

export const fieldLabel = (field) =>
  FIELDS[field] || `Which field has the ${field}?`;

/** The field to offer first: one with the same name, or the one that names each row. */
export const firstField = (field, { fields, key_field }) =>
  fields.includes(field) ? field : key_field || fields[0];

/** Put the templates under their headings, in the order they arrive. */
export function grouped(templates) {
  const groups = new Map();
  for (const t of templates)
    groups.set(t.group, [...(groups.get(t.group) || []), t]);
  return [...groups];
}

/** What a column asks or works out. A rule shows its numbers, not their names. */
export function asks({ definition }, columns) {
  const { answer, column, instruction, formula, params, prompt } = definition;
  if (answer)
    return columns
      .find((c) => c.name === column)
      .definition.answers.find((a) => a.name === answer).prompt;
  if (formula)
    return formula.replace(/[a-zA-Z]\w*/g, (word) =>
      Object.hasOwn(params || {}, word) ? params[word] : word,
    );
  return instruction || prompt;
}

/** Why a template cannot be added here, and what to do instead. */
export function clashText(columns, table) {
  const names = taken({ columns }, table);
  if (!names.length) return "";
  const list = new Intl.ListFormat("en").format(
    names.map((name) => `“${name}”`),
  );
  return `This table already has ${list}, so this template can’t be added as it is. ${
    // A field comes from the file and keeps its name.
    names.some((name) => table.fields.includes(name))
      ? "Use what your file has, or choose “Add column”, then “The web”, and ask the same with another name."
      : "Rename what is there under “Columns” on the Grid, then come back."
  }`;
}

/** Names the table already uses, so the template cannot add them again. */
export const taken = (template, { fields, columns }) =>
  template.columns
    .map((c) => c.name)
    .filter((n) => fields.includes(n) || columns.some((c) => c.name === n));
