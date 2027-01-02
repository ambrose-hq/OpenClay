import { columnName } from "./ai.js";
import { PROVIDERS, providerName } from "./providers.js";

/* Column names */

// Words that a formula reads in its own way, so it could not use such a column.
const RESERVED = new Set(
  "False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield".split(
    " ",
  ),
);
const takenNames = ({ fields, columns }, others = []) =>
  new Set(
    [...fields, ...columns.map((c) => c.name), ...others].map((n) =>
      n.toLowerCase(),
    ),
  );

/** The first free name like this one: email_check, then email_check_2. */
export function freeName(base, table, others) {
  const taken = takenNames(table, others);
  for (let n = 1; ; n++) {
    const end = n > 1 ? "_" + n : "";
    const name = base.slice(0, 63 - end.length) + end;
    if (!taken.has(name.toLowerCase()) && !RESERVED.has(name)) return name;
  }
}

/** Why a new column cannot have this name. Undefined when it can. */
export function nameProblem(name, table, others) {
  if (!name) return "Write a column name.";
  if (!/^[a-zA-Z][a-zA-Z0-9_]*$/.test(name)) {
    const idea = columnName(name.normalize("NFD").replace(/\p{M}/gu, ""));
    return (
      "Use only letters, numbers and _ in the column name, starting with a letter." +
      (idea ? ` Try “${freeName(idea, table, others)}”.` : "")
    );
  }
  if (name.length > 63) return "Use 63 characters or fewer in the column name.";
  if (RESERVED.has(name))
    return `A rule could not use a column called “${name}”. Try “${freeName(name + "_column", table, others)}”.`;
  if (others?.some((n) => n.toLowerCase() === name.toLowerCase()))
    return "The two columns need different names.";
  if (takenNames(table).has(name.toLowerCase()))
    return `This table already has “${name}”. Try “${freeName(name, table, others)}”.`;
}

/* Which services a form needs */

/** What the forms ask the server for. A part that fails is left out. */
export const NOTHING_KNOWN = { keys: null, test_mode: false, manage: true };

const SEARCH = PROVIDERS["Web search"];
const MODELS = PROVIDERS["AI model"];
const either = (ids) =>
  new Intl.ListFormat("en-GB", { type: "disjunction" }).format(
    ids.map(providerName),
  );
const addKey = (manage) =>
  manage
    ? "Add one on the Keys page."
    : "Ask a workspace owner to add one on the Keys page.";
const NO_PRICE =
  "Whoever runs the server can add it to OPENCLAY_PRICES. Until then, no answers can be found with it.";

/** What is missing for these services, each with the price it needs. */
const missing = ({ keys, test_mode, manage }, needs) =>
  test_mode || !keys
    ? []
    : needs.flatMap(([id, price]) => {
        const key = keys.find((k) => k.provider === id);
        if (!key)
          return `There is no ${providerName(id)} key yet. ${addKey(manage)}`;
        return key.missing_prices.includes(price)
          ? `The server has no price for ${providerName(id)}. ${NO_PRICE}`
          : [];
      });

/** What to know before checking addresses. Only warnings: the column can be added. */
export const emailWarnings = (services) =>
  missing(services, [["reoon", "reoon"]]);

/** The same before asking the services that `form` names for people. */
export const contactWarnings = (services, form) =>
  missing(services, [
    ...FINDERS[form.from].map((id) => [id, FINDER_PRICES[id]]),
    ...(form.verify_emails ? [["reoon", "reoon"]] : []),
    ...(form.mobile_numbers ? [["fullenrich", "fullenrich.mobile"]] : []),
  ]);

/**
 * What to know before asking the web for a person. `provider` is the AI service
 * that the server uses by itself, when it could be read.
 */
export function personWarnings({ keys, test_mode, manage, provider }) {
  if (test_mode || !keys) return [];
  const saved = (id) => keys.find((k) => k.provider === id);
  const warnings = [];
  const search = Object.keys(SEARCH).filter(saved);
  if (!search.length)
    warnings.push(
      `Searching the web needs a ${either(Object.keys(SEARCH))} key. ${addKey(manage)}`,
    );
  // Other names in the list are for things this form does not use.
  const unpriced = search.filter((id) => saved(id).missing_prices.includes(id));
  for (const id of unpriced)
    warnings.push(
      `The server has no price for ${providerName(id)}` +
        // Such a service is never asked, so another one has to do the work.
        (unpriced.length < search.length
          ? ", so the price of a run is not known. Whoever runs the server can add it to OPENCLAY_PRICES."
          : `. ${NO_PRICE}`),
    );
  if (provider && !saved(provider)) {
    const other = Object.keys(MODELS).filter(saved);
    warnings.push(
      `This may need a key for ${providerName(provider)}, the AI service this server uses. ${addKey(manage)}` +
        (other.length
          ? ` You have a key for ${either(other)}. “The web” lets you choose that one.`
          : ""),
    );
  }
  return warnings;
}

/* Adding a column that costs money to fill */

/** Whether this is the column that was asked for, and not one with its name. */
export const isSame = (column, body) => {
  const saved = column.definition ?? {};
  return (
    column.name === body.name &&
    (body.role
      ? column.source === "contacts" &&
        // The server leaves out an option that is off.
        Object.entries(body).every(
          ([key, value]) => String(saved[key] ?? false) === String(value),
        )
      : body.formula
        ? saved.formula === body.formula
        : column.source === body.source &&
          saved.input_field === body.input_field &&
          saved.prompt === body.prompt)
  );
};

/**
 * Add a column once. When the answer gets lost, look whether the
 * column is there. `send` adds it and throws errors with the `status` of a refusal,
 * and `list` reads the table's columns. `wasLost` says that the same column was sent
 * before without a clear answer. `error.lost` means that nobody can tell yet.
 */
export async function addOnce({ body, wasLost, send, list }) {
  const added = async () =>
    (await list()).some((column) => isSame(column, body));
  const lost = () =>
    Object.assign(
      new Error(`The server gave no clear answer about “${body.name}”.`),
      { lost: true },
    );
  if (wasLost) {
    const there = await added().catch(() => null);
    if (there) return;
    if (there === null) throw lost();
  }
  try {
    await send();
  } catch (error) {
    const there = await added().catch(() => null);
    if (there) return;
    // A refusal is an answer. A dropped line or a server error is not.
    const refused = error.status >= 400 && error.status < 500;
    if (refused && !(wasLost && there === null)) throw error;
    throw lost();
  }
}

/* Checking email addresses */

export const EMAIL_STATUS = {
  valid: "works",
  invalid: "does not work",
  risky: "may work",
  unknown: "could not be checked",
};

/** The field that most likely holds email addresses. "" when none looks like it. */
export const emailField = ({ fields }) =>
  fields.find((f) => /e-?mail/i.test(f)) ??
  fields.find((f) => /mail/i.test(f)) ??
  "";

/** The request for the column with the status of each address. */
export const emailCheck = ({ name, input_field }) => ({
  name,
  source: "reoon",
  input_field,
  prompt: "Does this email address work?",
});
/** The request for the yes or no column that reads it. */
export const canEmail = (name, check) => ({
  name,
  formula: `${check} != "invalid"`,
});

/* A person at each company */

export const LONGEST_TITLE = 120;

/** The field that most likely holds websites. */
export const siteField = ({ fields, key_field }) =>
  fields.find((f) => /domain|website/i.test(f)) ?? key_field ?? fields[0];

export function titleProblem(title) {
  const text = title.trim();
  if (!text) return "Write a job title, such as Head of Sales.";
  if (text.length > LONGEST_TITLE)
    return `This job title is too long. Use ${LONGEST_TITLE} characters or fewer.`;
  if (text.includes("{{")) return "Remove {{ from the job title.";
}

/** A free column name for a job title. "" while there is nothing to go by. */
export function titleName(title, table) {
  const base = columnName(title.normalize("NFD").replace(/\p{M}/gu, ""))
    .split("_")
    // Words typed in capitals, such as CEO, stay that way.
    .map((word) => (/^[A-Z][A-Z0-9]+$/.test(word) ? word : word.toLowerCase()))
    .join("_");
  return base && freeName(base, table);
}

export const personColumn = ({ title, name, input_field, checker }) => ({
  name,
  source: "web",
  input_field,
  prompt: `Who is the ${title.trim().replace(/\s+/g, " ")} at this company now? Give only the person's full name.`,
  value_type: "string",
  checker,
});

/** The services to ask for people, in order. The web is asked another way. */
export const FINDERS = {
  hunter: ["hunter"],
  apollo: ["apollo"],
  both: ["hunter", "apollo"],
};
const FINDER_PRICES = { hunter: "hunter.contacts", apollo: "apollo.contact" };
export const MOST_PEOPLE = 5;

/** Where to look until someone chooses: wherever there is a key that works. */
export function firstPlace({ keys }) {
  const [hunter, apollo] = FINDERS.both.map((id) =>
    keys?.some(
      (k) => k.provider === id && !k.missing_prices.includes(FINDER_PRICES[id]),
    ),
  );
  if (hunter && apollo) return "both";
  return hunter ? "hunter" : apollo ? "apollo" : "web";
}

/** The request for people with their work emails. */
export const contactColumn = (form) => ({
  name: form.name,
  input_field: form.input_field,
  role: form.title.trim().replace(/\s+/g, " "),
  limit: Number(form.limit),
  providers: FINDERS[form.from],
  verify_emails: form.verify_emails,
  mobile_numbers: form.mobile_numbers,
});

/* Showing people */

const SOURCES = { hunter: "Hunter", apollo: "Apollo" };

/** Whether an answer is a list of people that a people search found. */
export const isPeople = (value) =>
  Array.isArray(value) &&
  value.length > 0 &&
  value.every(
    (p) =>
      p !== null &&
      typeof p === "object" &&
      typeof p.name === "string" &&
      typeof p.source === "string" &&
      Object.hasOwn(SOURCES, p.source),
  );

const words = (value) =>
  typeof value === "string" ? value.trim().replace(/\s+/g, " ") : "";
const personName = (person) => words(person.name) || "No name";

/** People in one line: "Jane Doe, Head of Sales and 2 more". */
export function peopleText(people) {
  const [first, ...rest] = people;
  const title = words(first.title);
  return (
    personName(first) +
    (title && ", " + title) +
    (rest.length ? ` and ${rest.length} more` : "")
  );
}

// One plain address. Anything that could add to a mail link is left as text.
const PLAIN_EMAIL =
  /^[a-z0-9][a-z0-9._+-]*@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$/i;
export const mailLink = (email) =>
  typeof email === "string" && email.length <= 254 && PLAIN_EMAIL.test(email)
    ? "mailto:" + email
    : undefined;

/** What the details panel shows about one person. Empty parts are left out. */
export function personDetails(person) {
  const status = words(person.email_status);
  return {
    name: personName(person),
    title: words(person.title),
    email: words(person.email),
    link: mailLink(person.email),
    status:
      status && Object.hasOwn(EMAIL_STATUS, status)
        ? `This address ${EMAIL_STATUS[status]}`
        : status,
    mobile: words(person.mobile),
    source: "From " + SOURCES[person.source],
  };
}
