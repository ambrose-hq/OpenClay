import assert from "node:assert/strict";
import test from "node:test";
import {
  asks,
  clashText,
  fieldLabel,
  firstField,
  grouped,
  taken,
} from "../app/lib/templates.js";

const columns = [
  { name: "staff", definition: { prompt: "How many people?" } },
  {
    name: "fits",
    definition: {
      formula: "least <= staff <= most and staff != least_ever",
      params: { least: 0, most: 500 },
    },
  },
  {
    name: "round",
    definition: {
      prompt: "The latest round",
      answers: [{ name: "size", prompt: "How much?" }],
    },
  },
  { name: "size", definition: { column: "round", answer: "size" } },
  { name: "line", definition: { instruction: "Greet {{staff}}" } },
];

test("each column says what it asks or works out", () => {
  assert.deepEqual(
    columns.map((c) => asks(c, columns)),
    [
      "How many people?",
      "0 <= staff <= 500 and staff != least_ever",
      "The latest round",
      "How much?",
      "Greet {{staff}}",
    ],
  );
});

test("a template is matched to the table's own fields", () => {
  const table = { fields: ["Name", "Site"], key_field: "Site", columns: [] };
  assert.equal(firstField("domain", table), "Site");
  assert.equal(firstField("Name", table), "Name");
  assert.match(fieldLabel("domain"), /company website/);
  assert.match(fieldLabel("city"), /the city/);
});

test("names already in the table are found among fields and columns", () => {
  const table = { fields: ["staff"], columns: [{ name: "line" }] };
  assert.deepEqual(taken({ columns }, table), ["staff", "line"]);
});

test("templates stay in order under their headings", () => {
  const [a, b, c] = ["A", "B", "A"].map((group, id) => ({ group, id }));
  assert.deepEqual(grouped([a, b, c]), [
    ["A", [a, c]],
    ["B", [b]],
  ]);
});

test("a template that does not fit says what to do instead", () => {
  const table = { fields: ["staff"], columns: [{ name: "line" }] };
  const one = clashText([columns[0]], table);
  assert.match(one, /^This table already has “staff”,/);
  assert.match(one, /“Add column”.*“The web”.*another name/);
  assert.match(
    clashText(columns, table),
    /has “staff” and “line”,.*“Add column”/,
  );
  // A column can be renamed, and a field of the file cannot.
  assert.match(clashText([columns[4]], table), /line.*Rename.*“Columns”/);
  assert.equal(clashText([columns[2]], table), "");
});
