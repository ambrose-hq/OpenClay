const REASONS = new Map([
  ["missing or oversized key", "The key is blank or too long"],
  [
    "invalid field count or character",
    "Wrong number of columns, or an unreadable character",
  ],
  ["invalid domain", "Not a valid website address"],
]);

export const problemText = (reason) => REASONS.get(reason) || reason;

/**
 * Every row an import left out. Problems come first because they need fixing.
 * `pasted` holds the websites someone typed, for an import that had no file.
 */
export function skippedRows({ duplicate_lines, invalid_rows, pasted }) {
  // Line 1 is the header, so line 2 is the first website.
  const typed = (line) => pasted && { typed: pasted[line - 2] };
  return [
    ...invalid_rows.map(({ line, reason }) => ({
      line,
      ...typed(line),
      text: pasted ? problemText("invalid domain") : problemText(reason),
    })),
    // The API does not say whether a repeat was in the file or in the table.
    ...duplicate_lines.map((line) => ({
      line,
      ...typed(line),
      text: pasted ? "Already in this list" : "Already in this file or table",
    })),
  ];
}

const rows = (n) => n.toLocaleString("en-US") + (n === 1 ? " row" : " rows");

export function summary({ inserted, updated, duplicate_lines, invalid_rows }) {
  // An import from a CRM has no lines to skip.
  if (updated !== undefined)
    return `${rows(inserted)} added. ${rows(updated)} updated.`;
  const repeats = duplicate_lines.length;
  const problems = invalid_rows.length;
  return [
    `${rows(inserted)} added.`,
    repeats &&
      `${rows(repeats)} skipped as ${repeats === 1 ? "a repeat" : "repeats"}.`,
    problems && `${rows(problems)} skipped because of a problem.`,
    !repeats && !problems && "No rows skipped.",
  ]
    .filter(Boolean)
    .join(" ");
}

export function sameFields(tableFields, fields) {
  return (
    tableFields?.length === fields.length &&
    new Set(fields).size === fields.length &&
    fields.every((field) => tableFields.includes(field))
  );
}

// The first CSV record. A quoted header can contain commas and line breaks.
const FIELD = /(?:"[^"]*(?:""[^"]*)*"[^,\r\n]*|[^,\r\n]*)/.source;
const HEADER = new RegExp(`^${FIELD}(?:,${FIELD})*`);

/** Throws a message to show the person when a file cannot be imported. */
export function checkFile(text, what = "file") {
  if (!text.trim()) throw new Error(`This ${what} is empty.`);
  const [header] = text.match(HEADER);
  if (!header)
    throw new Error(
      `The first line of this ${what} is blank. Put the headers there.`,
    );
  if (/[\ufffd\0]/.test(header))
    throw new Error(
      "This does not look like a CSV file. Save it as CSV UTF-8 and try again.",
    );
  if (!text.slice(header.length).trim())
    throw new Error(`This ${what} has headers but no rows.`);
}

export function importError(message, tableName) {
  return message === "Mapping and key must match the existing table"
    ? `These rows do not use the same row key as “${tableName}”. Pick the key that table was made with, or make a new table.`
    : message;
}

/** The formula that loads a table's live link into Google Sheets. */
export const sheetFormula = (origin, link) =>
  `=IMPORTDATA("${origin}/api${link}")`;
