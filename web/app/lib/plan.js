import { columnName } from "./ai.js";
import { plainly } from "./filters.js";
import { isSite } from "./lists.js";
import { PROVIDERS, providerName } from "./providers.js";

/**
 * The facts a plan can look up. `prompt` is the server's own wording, which it
 * needs to see to use company data. `order` is where to ask, best first. A
 * field of the file holds the fact when its name `looks` like it and has `only`
 * these words, so "Revenue per employee" is not a number of employees.
 */
export const FACTS = {
  employees: {
    title: "Employees",
    prompt: "Employee count",
    type: "number",
    order: ["apollo", "hunter", "pdl"],
    looks: /employee|head ?count|\bstaff\b|(company|team) size/,
    only: "employees employee headcount head staff company team size number num no of count total current estimated approximate linkedin range on full time",
  },
  funding: {
    title: "Funding",
    prompt: "Total funding raised in USD",
    type: "number",
    order: ["apollo", "pdl"],
    looks: /funding|raised/,
    only: "total funding raised amount in us usd dollars",
  },
  industry: {
    title: "Industry",
    prompt: "Industry",
    type: "string",
    order: ["hunter", "apollo", "pdl"],
    looks: /industry|\bsector\b/,
    only: "company primary main industry sector group name linkedin",
  },
  location: {
    title: "Location",
    prompt: "Headquarters location",
    type: "string",
    order: ["apollo", "hunter", "pdl"],
    looks: /headquarter|\bhq\b|location|\bcountry\b|\bcity\b/,
    only: "company primary main headquarters headquarter hq location country region state city address billing name linkedin",
  },
};
const list = (items, type = "conjunction") =>
  new Intl.ListFormat("en-GB", { type }).format(items);
const count = (n) => n.toLocaleString("en-US");
const short = (text) => (text.length > 40 ? text.slice(0, 39) + "…" : text);

/* Lines */

let made = 0;
const line = (kind, rest) => ({
  id: ++made,
  kind,
  // Left empty, these follow the keys and the file, so a new key is used.
  where: "",
  field: "",
  name: "",
  question: "",
  low: "",
  high: "",
  count: "show",
  ...rest,
});

/** `lines` is null until something was suggested or added. */
export const newPlan = (goal) => ({
  id: ++made,
  goal,
  lines: null,
  left: [],
  extra: [],
  site: undefined,
  ai: {},
});

const withLines = (plan, change) => ({
  ...plan,
  lines: change(plan.lines || []),
});
export const addLine = (plan, kind, rest) =>
  withLines(plan, (lines) =>
    FACTS[kind] && lines.some((l) => l.kind === kind)
      ? lines
      : [
          ...lines,
          line(kind, { ...(kind === "ask" && { count: "yes" }), ...rest }),
        ],
  );
export const updateLine = (plan, id, change) =>
  withLines(plan, (lines) =>
    lines.map((l) => (l.id === id ? { ...l, ...change } : l)),
  );
export const removeLine = (plan, id) =>
  withLines(plan, (lines) => lines.filter((l) => l.id !== id));
/** Put an empty question where a line about the whole goal was. */
export const replaceLine = (plan, id) =>
  withLines(plan, (lines) =>
    lines.map((l) => (l.id === id ? line("ask", { count: "yes" }) : l)),
  );

/* From the server's suggestion to lines */

const FLIP = { "<": ">", "<=": ">=", ">": "<", ">=": "<=" };

/** The limits that one part of a rule sets. Nothing when it says more than that. */
function limits(text, params) {
  const words = text.split(/\s*([<>]=?)\s*/);
  const value = (word) =>
    Object.hasOwn(params, word)
      ? params[word]
      : /^\d+(\.\d+)?$/.test(word)
        ? Number(word)
        : undefined;
  const at = words.findIndex((w, i) => i % 2 === 0 && value(w) === undefined);
  // "low <= name <= high", or one side of it.
  if (at < 0 || !(words.length === 3 || (words.length === 5 && at === 2)))
    return;
  const found = { name: words[at], low: "", high: "" };
  for (const [op, word] of [
    [FLIP[words[at - 1]], words[at - 2]],
    [words[at + 1], words[at + 2]],
  ]) {
    if (!op) continue;
    const number = value(word);
    const side = op[0] === ">" ? "low" : "high";
    if (!Number.isFinite(number) || found[side]) return;
    // These count people or dollars, so "over 100" is at least 101.
    const next =
      side === "low" ? Math.floor(number) + 1 : Math.ceil(number) - 1;
    found[side] = String(op.length > 1 ? number : next);
  }
  return found;
}

/**
 * Turn a suggestion into lines a person can check. Lines are told apart by
 * their shape, because their names come from the person's own words.
 */
export function fromSuggestion({ columns }) {
  const lines = [];
  const byName = new Map();
  const left = [];
  let rule;
  for (const column of columns) {
    const { name, prompt = "" } = column;
    if (column.role) {
      left.push(column.role);
      continue;
    }
    if (column.formula) {
      rule = column;
      continue;
    }
    const kind =
      column.waterfall &&
      Object.keys(FACTS).find((k) => FACTS[k].prompt === prompt);
    const next = kind
      ? line(kind, { hint: name, order: column.waterfall })
      : line("ask", {
          hint: name,
          question: prompt,
          suggested: prompt,
          open: column.value_type !== "bool",
          count: column.value_type === "bool" ? "show" : "",
        });
    lines.push(next);
    byName.set(name, next);
  }
  const extra = [];
  const { formula = "", params = {} } = rule || {};
  // With "or" or brackets the parts do not stand alone.
  const parts = /\bor\b|[()[\]"']/.test(formula)
    ? [formula]
    : formula.split(/\s+and\s+/).filter(Boolean);
  for (const part of parts) {
    const [, not, name] = /^(not\s+)?(\w+)$/.exec(part.trim()) || [];
    const asked = byName.get(name);
    if (asked?.kind === "ask" && !asked.open && asked.count === "show") {
      asked.count = not ? "no" : "yes";
      continue;
    }
    const found = limits(part.trim(), params);
    const fact = byName.get(found?.name);
    if (
      FACTS[fact?.kind]?.type === "number" &&
      !(found.low && fact.low) &&
      !(found.high && fact.high)
    ) {
      fact.low ||= found.low;
      fact.high ||= found.high;
      continue;
    }
    extra.push(
      part.replace(/\w+/g, (w) => (Object.hasOwn(params, w) ? params[w] : w)),
    );
  }
  const only = lines.length === 1 && lines[0].kind === "ask";
  return { lines, left, extra, only };
}

/* Words */

const WHOLE = /^Does the company match this description\? /;
const HIRING =
  /^Is the company currently hiring for the roles described in this goal\? /;
const PART = /^Does this describe the company: "([^]*)"\?$/;
const ABOUT_ONE =
  /^(does|is|has|was|will|can)\s+(?:(?:this|the)\s+(?:company|business|firm)|it)\s+([^?]+?)\s*\?*$/i;
// "currentlies" is not a word, so questions with one of these stay as typed.
const NOT_A_VERB =
  /(?<!^(supp|app|re|comp|imp|multip|f))ly$|^(also|still|even|only|ever|never|not|no|now|just|often|always|sometimes|already|both|either|website|site|page|blog|team|product)$/i;
const YES_OR_NO =
  /^(is|are|am|does|do|did|has|have|had|can|could|was|were|will|would|should)\b/i;

function conjugate(verb) {
  if (/^have$/i.test(verb)) return "has";
  if (/[^aeiou]y$/i.test(verb)) return verb.slice(0, -1) + "ies";
  return verb + (/(s|x|z|ch|sh|o)$/i.test(verb) ? "es" : "s");
}

/** What must be true, in words, when the answer to a question has to be yes or no. */
export function phrase(question, wanted, { suggested, only } = {}) {
  const yes = wanted === "yes";
  const text = question.trim().replace(/\s+/g, " ");
  // These stand for the server's own question only, not for an edited one.
  const own = question === suggested;
  if (own && HIRING.test(text)) return yes ? "is hiring" : "is not hiring";
  if (own && WHOLE.test(text)) {
    const goal = only ? "your goal" : "the rest of your goal";
    return yes ? `matches ${goal}` : `does not match ${goal}`;
  }
  const [, words] = PART.exec(text) || [];
  if (words) return `${yes ? "" : "not "}“${words}”`;
  const [, asked, rest] = ABOUT_ONE.exec(text) || [];
  const verb = rest?.split(" ")[0];
  const does = /^does$/i.test(asked);
  if (
    !rest ||
    (does ? NOT_A_VERB : /^(not|no|never)$/i).test(verb) ||
    (does && /[^a-z-]/i.test(verb))
  )
    return `“${text.length > 90 ? text.slice(0, 89) + "…" : text}” is ${wanted}`;
  if (!does) return `${asked.toLowerCase()} ${yes ? "" : "not "}${rest}`;
  return yes ? conjugate(verb) + rest.slice(verb.length) : `does not ${rest}`;
}

const amount = (kind, n) =>
  (kind === "funding" ? "$" : "") + Number(n).toLocaleString("en-US");
function limitWords({ kind, low, high }) {
  const what = kind === "funding" ? "raised" : "employees";
  const [from, to] = [amount(kind, low), amount(kind, high)];
  if (low && high)
    return Number(low) === Number(high)
      ? `exactly ${from} ${what}`
      : `${from} to ${to} ${what}`;
  return low ? `at least ${from} ${what}` : `at most ${to} ${what}`;
}

/* Names */

const NAME = /^[a-zA-Z][a-zA-Z0-9_]{0,62}$/;
// Python cannot read these as names, so neither can a rule.
const RESERVED = new Set(
  (
    "false none true and as assert async await break class continue def del elif " +
    "else except finally for from global if import in is lambda nonlocal not or " +
    "pass raise return try while with yield"
  ).split(" "),
);

/** A name for a question's column, such as sells_to_hospitals. */
function nameFor({ kind, hint, question, suggested }) {
  if (kind !== "ask") return hint || kind;
  if (hint && question === suggested && hint !== "answer") return hint;
  const words = phrase(question, "yes")
    .replace(/^is\s+/, "")
    .replace(/” is yes$/, "")
    .normalize("NFD")
    .replace(/\p{M}/gu, "");
  const name = columnName(words).toLowerCase();
  return (
    (name.length > 40 ? name.slice(0, 41).replace(/_[^_]*$/, "") : name).slice(
      0,
      40,
    ) || "question"
  );
}

/** The first free name: name, name_2, name_3 and so on. */
function free(name, taken) {
  let next = name;
  for (let n = 2; taken.has(next.toLowerCase()); n++) next = `${name}_${n}`;
  taken.add(next.toLowerCase());
  return next;
}

function badName(name, taken) {
  if (!NAME.test(name))
    return name.length > 63 && NAME.test(name.slice(0, 63))
      ? "Use 63 characters or fewer in the column name."
      : "Use only letters, numbers and _ in the column name, starting with a letter.";
  if (RESERVED.has(name.toLowerCase()))
    return `“${name}” cannot be used as a column name. Choose another one.`;
  if (taken.has(name.toLowerCase()))
    return `“${name}” is already the name of a field or column. Choose another one.`;
}

/* Values in the file */

// What an imported number can look like, and what a calculated column reads as well.
const PLAIN = /^[ \t\r\n]*-?(0|[1-9]\d*)(\.\d+)?(e[+-]?\d+)?[ \t\r\n]*$/i;
const WRITTEN = /^-?[$€£₹]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?%?$/;
const isPlain = (text) => PLAIN.test(text) && Number.isFinite(Number(text));

// What the server cuts off. It leaves a byte order mark, unlike trim().
const trim = (text) => text.replace(/^[^\S\ufeff]+|[^\S\ufeff]+$/g, "");

/** How the numbers in a field can be read for free, and what cannot be read. */
export function readNumbers(values) {
  const texts = values.map((v) => String(v ?? ""));
  const filled = texts.map(trim).filter(Boolean);
  const plain = texts.every((v) => !trim(v) || isPlain(v));
  const odd = plain
    ? []
    : texts.filter(
        (v) => trim(v) && (v.length >= 40 || !WRITTEN.test(trim(v))),
      );
  return {
    filled: filled.length,
    way: plain ? "input" : "calculated",
    unread: odd.length,
    example: odd.length ? trim(odd[0]) : undefined,
    samples: [...new Set(filled)].slice(0, 3),
  };
}

export const isWebsite = (value) => isSite(String(value ?? "").trim());

/** Reads each field of a table once. */
export function fieldReader(table) {
  const known = new Map();
  return (field) => {
    if (!known.has(field)) {
      const values = table.rows.map((row) => row.inputs[field]);
      known.set(field, {
        ...readNumbers(values),
        sites: values.filter(
          (v) => isWebsite(v) && !PROFILE.test(String(v).trim()),
        ).length,
      });
    }
    return known.get(field);
  };
}

// "NumberOfEmployees" is three words, and "LinkedIn" is one.
const plainWords = (field) =>
  field
    .replace(/(?<=[a-z])(?<!Linked|You|Git|Tik)(?=[A-Z])/g, " ")
    .toLowerCase()
    .replace(/[_\W]+/g, " ");
const mostlyUnread = ({ filled, unread }) => unread * 2 > filled;

// Pages about a company that are not its own website.
const PROFILE =
  /^(https?:\/\/)?([\w-]+\.)*(linkedin|crunchbase|twitter|x|facebook|instagram|youtube|tiktok|github|glassdoor|pitchbook|clearbit|google)\.com([/?#]|$)/i;
const NOT_A_SITE =
  /linkedin|crunchbase|twitter|facebook|instagram|youtube|tiktok|github|logo|image|picture|photo|icon|career|\bjobs?\b|blog|e ?mail(?! domain)/;

function guessSite({ fields, rows }, read) {
  const possible = fields.filter((f) => !NOT_A_SITE.test(plainWords(f)));
  const named = (words) =>
    possible.find(
      (f) => words.test(plainWords(f)) && (!rows.length || read(f).sites > 0),
    );
  return (
    named(/domain|site/) ??
    named(/\bweb\b|\burl\b/) ??
    // A field called "Company" can hold websites too.
    possible.find((f) => read(f).sites * 2 > rows.length) ??
    ""
  );
}

/** The field that holds a fact, or the one that seemed to and why it does not. */
function guessField({ looks, only, type }, { fields }, read) {
  const words = new Set(only.split(" "));
  const alike = fields.filter((f) => {
    const name = plainWords(f)
      .replace(/\bto date\b/, "")
      .trim();
    return (
      looks.test(name) &&
      name.split(/ +/).every((w) => words.has(w)) &&
      read(f).filled > 0
    );
  });
  if (type !== "number") return { field: alike[0] };
  const field = alike.find((f) => !mostlyUnread(read(f)));
  return { field, refused: field === undefined ? alike[0] : undefined };
}

const unreadWords = ({ filled, unread, example }) =>
  `${count(unread)} of ${count(filled)} values, such as ${short(example)}, cannot be read as ${unread === 1 ? "a number" : "numbers"}`;

/** Why a field with written numbers cannot be used. Undefined when it can. */
function unusable(field) {
  if (/[{}]/.test(field) || /^secret\./.test(field) || field !== field.trim())
    return `Some numbers in “${field}” are written like 1,200 or $40. Reading those does not work with this field name, because it has { or }, starts with “secret.”, or has a space at an end. Choose another field.`;
}

/* Which services can be asked */

const SEARCH = PROVIDERS["Web search"];
const MODELS = PROVIDERS["AI model"];
const DATA = ["apollo", "hunter", "pdl"];
const serviceName = (id) =>
  ({ apollo: "Apollo", hunter: "Hunter" })[id] || providerName(id);

/** What works with the saved keys, and in words what is missing. */
function services({ keys, setup, manage, plan }) {
  const saved = (ids) => keys.filter((k) => ids.includes(k.provider));
  const unpriced = (key) =>
    MODELS[key.provider]
      ? key.missing_prices.length > 0
      : key.missing_prices.includes(key.provider);
  const usable = (ids) =>
    saved(ids)
      .filter((k) => !unpriced(k))
      .map((k) => k.provider);
  /** Why none of these services can be used. */
  const why = (ids, wanted, use) => {
    const without = [
      ...new Set(saved(ids).map((k) => serviceName(k.provider))),
    ];
    if (without.length)
      return `Your ${list(without)} ${without.length === 1 ? "key has" : "keys have"} no price on the server, so ${use} cannot be used. Whoever runs the server can add it to OPENCLAY_PRICES.`;
    return `${use[0].toUpperCase() + use.slice(1)} needs ${wanted}. ${
      manage ? "Add one on the Keys page." : "Ask a workspace owner to add one."
    }`;
  };
  const data = usable(DATA);
  const search = usable(Object.keys(SEARCH));
  const models = usable(Object.keys(MODELS));
  const own = setup.test_mode || models.includes(setup.provider);
  const provider = models.includes(plan.ai.provider)
    ? plan.ai.provider
    : models[0];
  const model = (plan.ai.model || "").trim();
  const searchKey = `a search key (${list(Object.values(SEARCH), "disjunction")})`;
  const modelKey = `an AI model key (${list(Object.values(MODELS), "disjunction")})`;
  const noSearch = !search.length;
  const noModel = !models.length;
  const neither =
    noSearch &&
    noModel &&
    !saved(Object.keys(SEARCH)).length &&
    !saved(Object.keys(MODELS)).length;
  let web;
  if (setup.test_mode) web = undefined;
  else if (neither)
    web = `The web needs ${searchKey} and ${modelKey}. ${
      manage
        ? "Add both on the Keys page."
        : "Ask a workspace owner to add both."
    }`;
  else
    web =
      [
        noSearch && why(Object.keys(SEARCH), searchKey, "web search"),
        noModel && why(Object.keys(MODELS), modelKey, "AI"),
      ]
        .filter(Boolean)
        .join(" ") || undefined;
  return {
    data,
    noData:
      setup.test_mode || data.length
        ? undefined
        : why(DATA, "a People Data Labs key", "company data"),
    noWeb: web,
    // Which provider and model to send. Nothing means the server's own.
    ai: own || !models.length ? null : { providers: models, provider, model },
    // One search service without a price hides the price of every web question.
    unpricedSearch:
      setup.test_mode || noSearch
        ? []
        : saved(Object.keys(SEARCH))
            .filter(unpriced)
            .map((k) => serviceName(k.provider)),
  };
}

/* Checking and saving */

const NO_SITE = "This needs a field with the company’s website.";
const EXAMPLE = "such as “Does this company sell software?”";

function questionProblem({ question, suggested, open }) {
  const text = question.trim();
  if (!text) return `Write the question, ${EXAMPLE}`;
  if (text.includes("{{")) return "Remove {{ from the question.";
  if (question.length > 1500)
    return "This question is too long. Use 1,500 characters or fewer.";
  if (open && question === suggested)
    return `Rewrite this as a yes or no question about one company, ${EXAMPLE}`;
  if (question !== suggested && !YES_OR_NO.test(text))
    return `Write a yes or no question about one company, ${EXAMPLE}`;
}

function numberProblem({ low, high }) {
  if ([low, high].some((v) => v.trim() && !Number.isFinite(Number(v))))
    return "Write a number, or leave it empty.";
  if (Number(low) < 0 || Number(high) < 0)
    return "Write a number of 0 or more.";
  if (low.trim() && high.trim() && Number(low) > Number(high))
    return "“At least” is higher than “At most”.";
}

/**
 * Why the other places cannot be chosen. It says that it is about those, so a
 * line that works does not look broken.
 */
export function elsewhere({ places, problems }) {
  const off = places.filter((p) => p.off && !problems.includes(p.off));
  if (!off.length) return "";
  const names = off.map(({ label }, i) =>
    i ? label[0].toLowerCase() + label.slice(1) : label,
  );
  const reasons = [...new Set(off.map((p) => p.off))].map((reason) =>
    reason === NO_SITE
      ? "they need a field with the company’s website."
      : reason,
  );
  return `${list(names)} cannot be used: ${reasons.join(" ")}`;
}

/** Everything the page shows about one line, with its open choices filled in. */
function resolve(item, { table, read, setup }, site, able) {
  const fact = FACTS[item.kind];
  const notes = [];
  const problems = [];
  if (!fact) {
    const problem = questionProblem(item);
    if (problem) problems.push(problem);
    else if (!item.count) problems.push("Choose how it counts.");
    if (site === "") problems.push(NO_SITE);
    else if (able.noWeb) problems.push(able.noWeb);
    else if (able.ai && !able.ai.model) problems.push(NO_MODEL);
    return { place: "web", notes, problems, places: [] };
  }
  const guess = guessField(fact, table, read);
  const asked = fact.order.filter((id) => able.data.includes(id));
  const noData =
    able.noData ||
    (setup.test_mode || asked.length
      ? undefined
      : `Your company data services (${list(able.data.map(serviceName))}) do not have this.`);
  const places = [
    { id: "file", label: "A field in your file" },
    {
      id: "data",
      label: "Company data",
      off: site === "" ? NO_SITE : noData,
    },
    { id: "web", label: "The web", off: site === "" ? NO_SITE : able.noWeb },
  ];
  const place =
    item.where ||
    (guess.field !== undefined || site === ""
      ? "file"
      : noData
        ? "web"
        : "data");
  const { off } = places.find((p) => p.id === place);
  if (off) {
    problems.push(off);
    if (site !== "")
      notes.push("Or choose a field in your file, which is free.");
  }
  const field = item.field || guess.field || "";
  let values;
  let order;
  if (place === "file") {
    if (!table.fields.includes(field)) problems.push("Choose a field.");
    else {
      values = read(field);
      if (!values.filled) notes.push("This field is empty in every row.");
      if (item.kind === "funding")
        notes.push(
          "Its numbers are used as they are, so they must be in US dollars.",
        );
      if (fact.type === "number" && values.way === "calculated") {
        const reason = unusable(field);
        if (reason) problems.push(reason);
        else if (values.unread)
          notes.push(
            `${unreadWords(values)} and ${values.unread === 1 ? "stays" : "stay"} blank.`,
          );
      }
    }
  } else if (place === "data" && !off) {
    const web = !able.noWeb && !(able.ai && !able.ai.model);
    order = setup.test_mode
      ? item.order || [...fact.order, "web"]
      : [...asked, ...(web ? ["web"] : [])];
    const names = order.map((id) =>
      id === "web" ? "the web" : serviceName(id),
    );
    notes.push(
      names.length > 1
        ? `Asks ${names.join(", then ")}, until one has it.`
        : `Asks ${names[0]}.`,
    );
  } else if (place === "web" && !off && able.ai && !able.ai.model)
    problems.push(NO_MODEL);
  if (guess.refused !== undefined && !(place === "file" && field))
    notes.push(
      `“${guess.refused}” was not chosen, because ${unreadWords(read(guess.refused))}. You can still choose it.`,
    );
  const problem = fact.type === "number" && numberProblem(item);
  if (problem) problems.push(problem);
  return {
    place,
    places,
    field,
    order,
    notes,
    problems,
    way: values?.way,
    samples: values?.samples,
  };
}
const NO_MODEL = "Write the AI model to use, at the top of the plan.";

/** Whether a line decides who fits. */
const counts = ({ kind, count, low, high }) =>
  kind === "ask"
    ? count === "yes" || count === "no"
    : FACTS[kind].type === "number" && !!(low.trim() || high.trim());

function formulaFor({ kind, name, count, low, high }) {
  if (kind === "ask") return count === "no" ? `not ${name}` : name;
  return [
    low.trim() && `${name} >= ${Number(low)}`,
    high.trim() && `${name} <= ${Number(high)}`,
  ]
    .filter(Boolean)
    .join(" and ");
}

const title = ({ kind, question, suggested }, only) => {
  if (kind !== "ask") return FACTS[kind].title;
  if (question === suggested && HIRING.test(question)) return "Hiring";
  if (question === suggested && WHOLE.test(question))
    return only ? "Your goal" : "The rest of your goal";
  return "Yes or no question";
};

// "Find us firms" and "sell to us" are about people, not a country. In capitals
// it always counts, because nobody writes "tell US".
const COUNTRY =
  /(?<!\b(about|ask|bring|call|contact|contacts|contacting|email|find|for|get|give|help|helps|join|let|like|near|recommend|send|show|suggest|teach|tell|to|with)\s+)\bus\b/i;
const US = /\bU\.?S\.?A?\b|\bUnited States\b|\bAmerica/i;
/**
 * Whether the goal may ask for US companies and no line does. The line can have
 * been removed or rewritten. Hiring asks about the jobs, so it does not count as
 * a line about the country.
 */
const missesUS = ({ asked = "", lines }) =>
  (/\bUS\b/.test(asked) || COUNTRY.test(asked)) &&
  !(lines || []).some(
    ({ question }) => !HIRING.test(question) && US.test(question),
  );

/**
 * Check a plan against the table and the saved keys. `world` holds the table,
 * a reader for its fields, the keys, the server's own model and test mode, and
 * whether this person can save keys.
 */
export function checkPlan(plan, world) {
  const { table, read, setup } = world;
  const site = plan.site ?? guessSite(table, read);
  const able = services({ ...world, plan });
  const taken = new Set(
    [...table.fields, ...table.columns.map((c) => c.name)].map((n) =>
      n.toLowerCase(),
    ),
  );
  const items = plan.lines || [];
  // Names that were typed come first, so a worked out name never takes one.
  const named = new Map();
  for (const item of items.filter((l) => l.name)) {
    named.set(item.id, badName(item.name, taken));
    taken.add(item.name.toLowerCase());
  }
  for (const word of RESERVED) taken.add(word);
  const lines = items.map((item) => {
    const seen = resolve(item, world, site, able);
    if (named.get(item.id)) seen.problems.push(named.get(item.id));
    return {
      ...item,
      ...seen,
      paid: seen.place !== "file" && !setup.test_mode,
      title: title(item, plan.only),
      whole: item.question === item.suggested && WHOLE.test(item.question),
      name: item.name || free(nameFor(item), taken),
    };
  });
  const deciding = lines.filter(counts);
  const formula = deciding.map(formulaFor).join(" and ");
  // The same reason is said once, for all the lines it is about.
  const reasons = new Map();
  lines.forEach((l, i) =>
    l.problems.forEach((p) => reasons.set(p, [...(reasons.get(p) || []), i])),
  );
  const problems = [...reasons].map(([problem, at]) =>
    at.length > 1
      ? `Lines ${list(at.map((i) => String(i + 1)))}: ${problem}`
      : `Line ${at[0] + 1}, ${lines[at[0]].title}: ${problem}`,
  );
  for (const part of plan.extra)
    problems.push(
      `“${part}” in the suggested rule could not be turned into a line. Add a line for it, or remove it from the rule.`,
    );
  if (!lines.length) problems.push("Add a line first.");
  if (lines.length + (formula ? 1 : 0) > 100)
    problems.push(
      "This is more than the 100 lines a plan can have, with “fit” as one of them.",
    );
  // The server reads at most 1,000 characters and 100 small steps in a rule.
  const steps = formula.split(/\s+/).length * 2 + 3;
  if (formula.length > 1000 || steps > 100)
    problems.push(
      "Too many lines count at once. Set some of them to “Just show it”.",
    );
  const paid = lines.filter((l) => l.paid).length;
  const onWeb = lines.some(
    (l) => l.place === "web" || l.order?.includes("web"),
  );
  return {
    site,
    lines,
    problems,
    formula,
    fit: formula && free("fit", taken),
    words: deciding
      .map((l) =>
        l.kind === "ask"
          ? phrase(l.question, l.count, {
              suggested: l.suggested,
              only: plan.only,
            })
          : limitWords(l),
      )
      .join(", "),
    ai: able.ai,
    missed: missesUS(plan),
    siteless: site !== "" && table.rows.length > 0 && !(read(site)?.sites > 0),
    toKeys:
      world.manage && [able.noData, able.noWeb].some((why) => reasons.has(why)),
    warnings: onWeb
      ? able.unpricedSearch.map(
          (name) =>
            `Your ${name} key has no price on the server, so the price of every web question will be unknown. It needs a price in OPENCLAY_PRICES, or ${world.manage ? "delete the key" : "ask a workspace owner to delete the key"}.`,
        )
      : [],
    paid,
    free: lines.length - paid,
  };
}

function definition(item, { site, ai }) {
  const { name, kind, place, field } = item;
  // Left out, the server uses its own model, and its own second one for proof.
  const model = ai && { provider: ai.provider, model: ai.model };
  if (kind === "ask")
    return {
      name,
      source: "web",
      prompt: item.question.trim(),
      input_field: site,
      value_type: "bool",
      checker: true,
      ...model,
    };
  const { prompt, type: value_type } = FACTS[kind];
  if (place === "file")
    return value_type === "number" && item.way === "calculated"
      ? // Without its type this would be read as a yes or no rule.
        { name, formula: `{{${field}}}`, value_type }
      : { name, source: "input", input_field: field, prompt, value_type };
  if (place === "web")
    return {
      name,
      source: "web",
      prompt,
      input_field: site,
      value_type,
      checker: true,
      ...model,
    };
  return {
    name,
    prompt,
    input_field: site,
    value_type,
    waterfall: item.order,
    ...(item.order.includes("web") && model),
  };
}

// YAML refuses or changes these inside text, and JSON leaves them as they are.
const UNSAFE = /[\u007f-\u009f\u2028\u2029\ufeff\ufffe\uffff]/g;

/** The recipe that saves the whole plan in one go. Throws while a line cannot run. */
export function build(plan, world) {
  const seen = checkPlan(plan, world);
  if (seen.problems.length) throw new Error(seen.problems[0]);
  const columns = seen.lines.map((item) => definition(item, seen));
  if (seen.fit) columns.push({ name: seen.fit, formula: seen.formula });
  return JSON.stringify({
    version: 1,
    columns: columns.map((d) => ({ definition: d })),
  }).replace(
    UNSAFE,
    (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"),
  );
}

const CLASH = "Choose distinct column names not already in the table";
/**
 * Whether the server never said no, so the plan may have been saved. Each browser
 * has its own words for a lost connection, but all of them throw a TypeError.
 */
const unanswered = ({ name, message }) =>
  name === "TypeError" ||
  (plainly(message) !== message && !/^Request failed \(4/.test(message));

const have = (table, names) =>
  names.every((name) => table.columns.some((c) => c.name === name));
/** The names of an earlier try that was saved after all. */
export const savedTry = (table, sent = []) =>
  sent.find((names) => have(table, names));

/**
 * Save a plan, but never twice. `sent` holds the column names of each earlier
 * try that was not refused, because the server can still finish one of those at
 * any moment. `send` saves and `look` reads the table again. `remember` keeps the
 * names before they are sent, so that they are known even if the person leaves,
 * and `forget` drops them when the server says no. `earlier` says that an older
 * try was saved.
 */
export async function savePlan({
  names,
  sent = [],
  send,
  look,
  remember,
  forget,
}) {
  const before = (table) => {
    const done = savedTry(table, sent);
    return done && { names: done, earlier: true };
  };
  if (sent.length) {
    const done = before(
      await look().catch((e) => {
        throw new Error(plainly(e.message));
      }),
    );
    if (done) return done;
  }
  remember(names);
  try {
    await send();
  } catch (error) {
    const lost = unanswered(error);
    if (!lost) forget(names);
    const now = await look().catch(() => null);
    // An earlier try can have finished after the look above.
    const done = now && before(now);
    if (done) return done;
    if (lost && now && have(now, names)) return { names };
    if (error.message !== CLASH) throw new Error(plainly(error.message));
    throw new Error(
      now
        ? "Someone just added a column with one of these names. The names below are new, so check them and try again."
        : "Some of these column names are taken now, and the table could not be read again. Try again.",
    );
  }
  return { names };
}

/**
 * Providers that check the proof of these columns and have no saved key. The
 * server can add its own, and without its key the first model is paid in vain.
 */
export const missingCheckers = (columns, names, keys) => [
  ...new Set(
    columns
      .filter((c) => names.includes(c.name))
      .map((c) => c.definition?.checker_provider)
      .filter((id) => id && !keys.some((k) => k.provider === id)),
  ),
];
