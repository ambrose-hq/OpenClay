import { RULES } from "./ask.js";
import { show } from "./format.js";

/** Every row, in the order it was added. */
export const NONE = { filters: [], sort: [] };
export const MOST_FILTERS = 12;
// The web server refuses a longer address, before the API can say why.
const LONGEST = 12000;
const TOO_LONG =
  "These filters are too long to use at once. Shorten the text in one, or remove one.";

export const isActive = ({ filters, sort }) =>
  filters.length > 0 || sort.length > 0;

/** Whether the server can read this as a number. It is numeric() in api/views.py. */
export const isPlain = (value) =>
  /^ *[+-]?([0-9]{1,200}(\.[0-9]{0,200})?|\.[0-9]{1,200}) *$/.test(value);

/** How many filled values of an imported field are plain numbers. */
export function numbersIn(rows, field) {
  const filled = rows
    .map((row) => String(row.inputs[field] ?? ""))
    .filter((v) => /[^ ]/.test(v));
  const others = filled.filter((v) => !isPlain(v));
  return {
    numbers: filled.length - others.length,
    others: others.length,
    example: others[0],
  };
}

// One company called 1010 does not make its field a field of numbers.
const mostlyNumbers = ({ numbers, others }) => numbers > 0 && numbers >= others;

/** Warn about values that number rules cannot read. Empty when there are none. */
export function skipped(found) {
  const { numbers, others, example } = found;
  if (!numbers || !others) return "";
  const [values, them] =
    others === 1
      ? [`1 value, ${example}, is not a plain number`, "it"]
      : [
          `${others.toLocaleString("en-US")} values, such as ${example}, are not plain numbers`,
          "them",
        ];
  const last = mostlyNumbers(found) ? `, and sorting puts ${them} last` : "";
  return `${values}. Number filters skip ${them}${last}.`;
}

const columnTarget = (column) => ({
  key: "column " + column.id,
  column_id: column.id,
  name: column.name,
  label: column.name + (column.hidden ? " (hidden)" : ""),
  type: column.value_type,
});
const fieldTarget = (field) => ({
  key: "field " + field,
  field,
  name: field,
  label: field,
});

/** Everything a filter or sort can use: imported fields, then columns. */
export const targets = ({ fields, columns }) => [
  ...fields.map(fieldTarget),
  ...columns.map(columnTarget),
];

const EMPTY = [
  { op: "blank", label: "is empty" },
  { op: "filled", label: "is not empty" },
];
const STATES = [
  { op: "failed", label: "failed on its last try" },
  { op: "weak", label: "has weak proof" },
  { op: "proven", label: "is not empty and has no weak proof" },
];
const compare = (input) => [
  { op: "eq", label: "is", input },
  {
    op: "ne",
    label: "is not",
    input,
    note: {
      text: "Empty cells are left out.",
      number:
        "Empty cells, and values that are not plain numbers, are left out.",
      either:
        "Empty cells are left out. With a number, so are values that are not plain numbers.",
    }[input],
  },
];
const amounts = (input) => [
  ...compare(input),
  { op: "gte", label: "is … or more", input: "number" },
  { op: "lte", label: "is … or less", input: "number" },
  { op: "gt", label: "is over", input: "number" },
  { op: "lt", label: "is under", input: "number" },
];
const CONTAINS = { op: "contains", label: "contains", input: "text" };
const KINDS = {
  number: [...amounts("number"), ...EMPTY],
  bool: [
    { op: "eq", label: "is yes", value: true },
    { op: "eq", label: "is no", value: false },
    EMPTY[0],
  ],
  date: [
    { op: "gte", label: "is on or after", input: "date" },
    { op: "lte", label: "is on or before", input: "date" },
    ...EMPTY,
  ],
  list: EMPTY,
  text: [...compare("text"), CONTAINS, ...EMPTY],
  // Some numbers and some text: what a person types decides how it is compared.
  mixed: [...amounts("either"), CONTAINS, ...EMPTY],
};

/** The rules to offer for a field or column. */
export function rulesFor({ field, type }, rows) {
  if (field === undefined) return [...(KINDS[type] || KINDS.text), ...STATES];
  const { numbers, others } = numbersIn(rows, field);
  return KINDS[!numbers ? "text" : others ? "mixed" : "number"];
}

const point = ({ field, column_id }) =>
  field === undefined ? { column_id } : { field };

/** The filter to send. Undefined while its value is missing or cannot be used. */
export function toFilter(target, { op, input, value }, typed = "") {
  const filter = { ...point(target), op };
  if (!input) return value === undefined ? filter : { ...filter, value };
  const text = typed.trim();
  if (!text || text.length > 2000) return;
  if (input === "number" || (input === "either" && isPlain(text))) {
    const number = Number(text);
    return Number.isFinite(number) ? { ...filter, value: number } : undefined;
  }
  return { ...filter, value: text };
}

function find({ field, column_id }, { columns }) {
  if (column_id == null) return fieldTarget(field);
  const column = columns.find((c) => c.id === column_id);
  return column ? columnTarget(column) : { label: "a deleted column" };
}

const WORDS = {
  ...RULES,
  ...Object.fromEntries(STATES.map(({ op, label }) => [op, () => label])),
};
const DATES = {
  gte: (v) => `is on or after ${v}`,
  lte: (v) => `is on or before ${v}`,
};

/** Say a filter in words, also one that this screen does not offer. */
export function describe(filter, table) {
  const { label, type } = find(filter, table);
  const { op, value } = filter;
  const say = (type === "date" && DATES[op]) || WORDS[op];
  return `${label} ${say ? say(value) : `${op} ${show(value ?? undefined)}`}`;
}

const ORDERS = {
  number: ["smallest first", "largest first"],
  bool: ["no first", "yes first"],
  date: ["earliest first", "latest first"],
};

/** Say in words how the rows are sorted. */
export const describeSort = (sort, table) =>
  sort
    .map((key) => {
      const { label, type } = find(key, table);
      const order = ORDERS[key.numeric ? "number" : type] || [
        "A first",
        "Z first",
      ];
      return `${label} (${order[key.direction === "desc" ? 1 : 0]})`;
    })
    .join(", then ");

/** Whether a sort key belongs to this field or column. */
export const sorts = (key, { field, column_id }) =>
  field === undefined ? key.column_id === column_id : key.field === field;

/** The order after a click on a heading: up, down, then the order added. */
export function nextSort(sort, target, rows) {
  const now = sort.length === 1 && sorts(sort[0], target) && sort[0].direction;
  if (now === "desc") return [];
  return [
    {
      ...point(target),
      direction: now ? "desc" : "asc",
      ...(target.field !== undefined &&
        mostlyNumbers(numbersIn(rows, target.field)) && { numeric: true }),
    },
  ];
}

// The server fills in the parts that a saved view leaves out.
const plain = (part) =>
  JSON.stringify(
    Object.entries(part)
      .filter(([key, v]) => v != null && !(key === "numeric" && !v))
      .sort(([a], [b]) => (a < b ? -1 : 1)),
  );
const parts = ({ filters, sort }) =>
  JSON.stringify([filters.map(plain), sort.map(plain)]);

/** Whether two queries ask for the same rows in the same order. */
export const same = (a, b) => parts(a) === parts(b);

function asked(query) {
  const text = "?query=" + encodeURIComponent(JSON.stringify(query));
  if (text.length > LONGEST) throw new Error(TOO_LONG);
  return text;
}
const saved = (query, view) =>
  view && same(view.query, query) && "?view_id=" + view.id;

/** Where to read the matching rows: a saved view as it is, or this query. */
export const address = (tableId, query, view) =>
  "/tables/" + tableId + (saved(query, view) || asked(query));

/**
 * Where to download the matching rows. Someone else can change a saved view, so
 * this asks for what the page shows, unless only the view is short enough.
 */
export function download(tableId, query, view) {
  const path = `/tables/${tableId}/export`;
  try {
    return path + asked(query);
  } catch (e) {
    if (!saved(query, view)) throw e;
    return path + saved(query, view);
  }
}

/** The rows with these ids, in the order of the ids. */
export function pick(rows, ids) {
  const known = new Map(rows.map((row) => [row.id, row]));
  return ids.map((id) => known.get(id)).filter(Boolean);
}

/** The rows to list. `found` can still be the answer to an earlier query. */
export function arrange(rows, query, found) {
  if (!isActive(query) || !found?.ids) return { rows, narrowed: false };
  return {
    rows: pick(rows, found.ids),
    narrowed: found.query.filters.length > 0,
  };
}

/** Say in plain words why the server refused a filter or a view. */
export function plainly(message) {
  if (message === "View name in use")
    return "Another view of this table already has that name. Choose a different one.";
  if (/^Request failed \((414|431)\)|at most 12000 characters/.test(message))
    return TOO_LONG;
  if (message === "Unknown column" || message === "Unknown input field")
    return "A filter or the order uses a column that was deleted. Remove it to see your rows.";
  if (/^Request failed/.test(message))
    return "Something went wrong on the server. Try again.";
  // The browsers' own words for no connection differ.
  if (/^(Failed to fetch|NetworkError|Load failed)/.test(message))
    return "The server could not be reached. Try again.";
  return message;
}
