/** Columns that hold people with email addresses. Only their answers show it. */
export const contactColumns = (table) =>
  table.columns.filter(
    (c) =>
      c.value_type === "list" &&
      table.rows.some((row) => row.values[c.id]?.[0]?.email),
  );

/** Yes or no columns, which can choose rows. */
export const yesNoColumns = (table) =>
  table.columns.filter((c) => c.value_type === "bool");

/**
 * Row ids for a choice: "all", "tag:<segment>", "yes:<column id>", or
 * "weak:<column id>" for a yes that rests on proof the checker rejected.
 */
export function chooseRows(table, choice, left = []) {
  const at = choice.indexOf(":");
  const [kind, value] = [choice.slice(0, at), choice.slice(at + 1)];
  return table.rows
    .filter(
      (row) =>
        !left.includes(row.id) &&
        (choice === "all" ||
          (kind === "tag" && row.tags.includes(value)) ||
          (kind === (row.weak.includes(Number(value)) ? "weak" : "yes") &&
            row.values[value] === true)),
    )
    .map((row) => row.id);
}

/** An address as the server writes it, where "bücher" is "xn--bcher-kva". */
function plain(address) {
  const text = String(address ?? "")
    .trim()
    .toLowerCase();
  const at = text.lastIndexOf("@") + 1;
  try {
    return text.slice(0, at) + new URL("http://" + text.slice(at)).hostname;
  } catch {
    return text;
  }
}

/**
 * Rows to leave out together with the emails that were shown. Another row can
 * have the same address, and would get the email in its place.
 */
export function sameAddress(table, to, ...emails) {
  const at = to.indexOf(":") + 1;
  const key = to.slice(at);
  const find = to.startsWith("column:")
    ? (row) => row.values[key]?.[0]?.email
    : (row) => row.inputs[key];
  const ids = new Set(emails.map((email) => email.row_id));
  const addresses = new Set(emails.map((email) => plain(email.to)));
  return table.rows
    .filter((row) => ids.has(row.id) || addresses.has(plain(find(row))))
    .map((row) => row.id);
}

/**
 * Emails that rest on answers which are out of date, each with the names of those
 * columns. The yes or no column that chose the rows counts too.
 */
export function outdatedEmails(table, choice, emails) {
  const [, id] = /^(?:yes|weak):(.+)$/.exec(choice) || [];
  const chose = table.columns.find((c) => c.id === Number(id));
  const old = new Set(
    table.rows
      .filter((row) => chose && row.outdated.includes(chose.id))
      .map((row) => row.id),
  );
  return emails
    .map((email) => ({
      row_id: email.row_id,
      to: email.to,
      names: [
        ...new Set([
          ...email.outdated,
          ...(old.has(email.row_id) ? [chose.name] : []),
        ]),
      ],
    }))
    .filter(({ names }) => names.length);
}

/**
 * Emails that use answers with weak proof. The column that chose the rows does
 * not count here: whoever picks the weak ones does so on purpose.
 */
export const weakEmails = (emails) => emails.filter(({ weak }) => weak.length);

/** Which emails a notice is about, out of all in the preview, and who gets them. */
const about = (emails, count) => [
  (count === 1 ? "This email" : `${emails.length} of these ${count} emails`) +
    (emails.length === 1 ? " uses" : " use"),
  emails.length === 1 ? "that person" : "those people",
];

const listed = (names) => [...new Set(names)].join(", ");

/** What to say about the emails from `outdatedEmails`. */
export function outdatedNotice(emails, count) {
  const [these, people] = about(emails, count);
  const names = listed(emails.flatMap(({ names }) => names));
  return `${these} answers that are out of date (${names}). Update them in the table first, or leave ${people} out.`;
}

/** What to say about the emails from `weakEmails`. */
export function weakNotice(emails, count) {
  const [these, people] = about(emails, count);
  const names = emails.flatMap(({ weak }) => weak);
  const [answers, them] =
    names.length === 1 ? ["an answer", "it"] : ["answers", "them"];
  return `${these} ${answers} with weak proof (${listed(names)}). Check ${them} in the table first, or leave ${people} out.`;
}

/** Ask for a preview. The server refuses an empty list, so it is not asked then. */
export const previewOf = async (send, path, body) =>
  body.row_ids.length ? send(path, body) : { emails: [], skipped: [] };

/** Group left out rows by reason, the most common reason first. */
export function byReason(skipped) {
  const groups = Map.groupBy(skipped, (s) => s.reason);
  return [...groups].sort((a, b) => b[1].length - a[1].length);
}

/** How long a batch takes when each mailbox sends one a minute, up to its limit. */
export function pace(count, limit, mailboxes = 1) {
  const days = Math.ceil(count / limit);
  if (days > 1) return `about ${days} days`;
  const minutes = Math.ceil(count / mailboxes);
  return minutes === 1 ? "about a minute" : `about ${minutes} minutes`;
}

/** A part of the people an email was sent to, like 12%. */
export const portion = (part, sent) =>
  sent ? Math.round((100 * part) / sent) + "%" : "";

/**
 * What to make of two versions' replies. A winner needs a gap that chance would
 * give less than one time in twenty.
 */
export function compare([a, b]) {
  const [sent, replied] = [a.sent + b.sent, a.replied + b.replied];
  const waiting = a.waiting + b.waiting;
  const rate = replied / sent;
  // With fewer replies than this the comparison itself is not reliable.
  if (Math.min(a.sent, b.sent) * Math.min(rate, 1 - rate) >= 5) {
    const gap = a.replied / a.sent - b.replied / b.sent;
    const spread = Math.sqrt(rate * (1 - rate) * (1 / a.sent + 1 / b.sent));
    if (Math.abs(gap) > 1.96 * spread)
      return `Version ${gap > 0 ? "A" : "B"} gets more replies. A gap this big is unlikely to be chance.`;
    if (!waiting) return "No clear winner. A gap this small can be chance.";
  }
  return "Too early to say which one works better.";
}

const RULES = [
  ["yes", () => "new == True and old != True"],
  ["no", () => "new == False and old != False"],
  ["above", (n) => `old <= ${n} and new > ${n}`],
  ["below", (n) => `old >= ${n} and new < ${n}`],
];

/** The alert formula for a choice. `text` is its number or written formula. */
export function alertRule(kind, text = "") {
  if (kind === "any") return null;
  if (kind === "formula") return text.trim();
  return RULES.find(([name]) => name === kind)[1](Number(text));
}

/** Turn a saved alert formula back into the choice that made it. */
export function readRule(formula) {
  if (!formula) return { kind: "any", text: "" };
  const number = formula.match(/ (-?[\d.]+)$/)?.[1] ?? "";
  const rule = RULES.find(([, write]) => write(number) === formula);
  return rule
    ? { kind: rule[0], text: number }
    : { kind: "formula", text: formula };
}

export const days = (n) => (n === 1 ? "1 day" : n + " days");
