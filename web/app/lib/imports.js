import { PROFILE, isSite } from "./lists.js";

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

/**
 * A value with a letter that could not be read, to show before the import. The
 * file is then not UTF-8, and guessing what it is could make wrong names.
 */
export function unreadable(text) {
  const at = text.indexOf("\ufffd");
  if (at < 0) return "";
  const before = text
    .slice(Math.max(0, at - 20), at)
    .match(/[^,;\t\r\n"]*$/)[0];
  const after = text.slice(at, at + 21).match(/^[^,;\t\r\n"]*/)[0];
  return (before + after).trim();
}

// The first CSV record. A quoted header can contain separators and line breaks.
const FIELD = /(?:"[^"]*(?:""[^"]*)*"[^,;\t\r\n]*|[^,;\t\r\n]*)/.source;
const HEADER = new RegExp(`^${FIELD}(?:[,;\\t]${FIELD})*`);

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

/** The records of a CSV file, one at a time, split like the server splits them. */
export function* readCSV(text, separator) {
  const plain = `[^${separator}\\r\\n]*`;
  const field = new RegExp(`"([^"]*(?:""[^"]*)*)"?(${plain})|(${plain})|`, "y");
  let at = text.startsWith("\ufeff") ? 1 : 0;
  while (at < text.length) {
    const record = [];
    do {
      field.lastIndex = at;
      const [all, quoted, rest, value] = field.exec(text);
      record.push(value ?? quoted.replaceAll('""', '"') + rest);
      at += all.length;
    } while (text[at] === separator && ++at);
    at += text.startsWith("\r\n", at) ? 2 : 1;
    yield record;
  }
}

const same = (a, b) => a.length === b?.length && a.every((v, i) => v === b[i]);

// Many companies share the website of a page like linkedin.com/company/acme.
const isProfile = (value) =>
  PROFILE.test(value) && /^(https?:\/\/)?[^/?#]+\/[^/?#]/i.test(value);

/**
 * "domain" when most of a file's keys look like websites, else "text".
 * `headers` are the names the server found, so they show which separator it used.
 */
export function keyType(headers, key, text) {
  const separator = [",", ";", "\t"].find((mark) =>
    same(headers, readCSV(text, mark).next().value),
  );
  const column = headers.indexOf(key);
  let seen = 0,
    filled = 0,
    sites = 0;
  for (const record of readCSV(text, separator ?? ",")) {
    // The first record is the header. The next 1,000 say enough about the rest.
    if (seen++ > 1000) break;
    const value = seen > 1 && record[column]?.trim();
    if (!value) continue;
    filled++;
    if (isSite(value) && !isProfile(value)) sites++;
  }
  return sites > filled / 2 ? "domain" : "text";
}

const PROBLEM = /(\d+) rows?: (.+?) \((lines? ([\d, ]+)(?: and more)?)\)\./g;

/**
 * Says in plain words why an import made no list. Other messages stay as they are.
 * `pasted` holds the websites someone typed, for an import that had no file.
 */
export function nothingAdded(message, pasted) {
  if (!message.startsWith("No table was made")) return message;
  const problems = [...message.matchAll(PROBLEM)];
  if (pasted) {
    const lines = problems
      .flatMap(([, , , , some]) => some.split(",").map(Number))
      .sort((a, b) => a - b)
      .slice(0, 5);
    const total = problems.reduce((sum, [, count]) => sum + +count, 0);
    // Line 1 is the header, so line 2 is the first website.
    const typed = lines
      .map((line) => pasted[line - 2])
      .map((site) => `“${site.length > 60 ? site.slice(0, 60) + "…" : site}”`);
    const more = total - lines.length;
    return `No list was made. ${problemText("invalid domain")}: ${typed.join(", ")}${more ? ` and ${more.toLocaleString("en-US")} more` : ""}. Write them like acme.com.`;
  }
  const reasons = problems.map(([, , reason]) => reason);
  return [
    "No list was made, because no row could be added.",
    ...problems.map(
      ([, count, reason, lines]) =>
        `${problemText(reason)}: ${rows(+count)} (${lines}).`,
    ),
    reasons.includes("invalid domain")
      ? "Choose another row key, or set Key type to text."
      : reasons.includes("missing or oversized key")
        ? "Choose another row key."
        : "Fix the file and try again.",
  ].join(" ");
}

export function importError(message, tableName) {
  return message === "Mapping and key must match the existing table"
    ? `These rows do not use the same row key as “${tableName}”. Pick the key that table was made with, or make a new table.`
    : message;
}

/** The formula that loads a table's live link into Google Sheets. */
export const sheetFormula = (origin, link) =>
  `=IMPORTDATA("${origin}/api${link}")`;
