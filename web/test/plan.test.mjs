import assert from "node:assert/strict";
import test from "node:test";
import {
  addLine,
  build,
  checkPlan,
  elsewhere,
  fieldReader,
  fromSuggestion,
  isWebsite,
  missingCheckers,
  newPlan,
  phrase,
  readNumbers,
  removeLine,
  replaceLine,
  savePlan,
  savedTry,
  updateLine,
} from "../app/lib/plan.js";

// What POST /v1/builder/preview answers, without the parts the page does not read.
const AI = { model: "gpt-6-luna", provider: "openai", params: {} };
const fact = (name, prompt, ...waterfall) => ({
  name,
  prompt,
  source: waterfall[0],
  checker: false,
  waterfall,
  input_field: "domain",
  ...AI,
});
const EMPLOYEES = fact("employees", "Employee count", "hunter", "pdl", "web");
const FUNDING = fact("funding", "Total funding raised in USD", "pdl", "web");
const INDUSTRY = fact("industry", "Industry", "hunter", "web");
const LOCATION = fact("location", "Headquarters location", "hunter", "web");
const ask = (name, prompt) => ({
  name,
  prompt,
  source: "web",
  checker: true,
  input_field: "domain",
  value_type: "bool",
  ...AI,
});
const part = (name, words) =>
  ask(name, `Does this describe the company: "${words}"?`);
const hiring = (goal) =>
  ask(
    "hiring",
    "Is the company currently hiring for the roles described in this goal? " +
      goal,
  );
const matches = (goal, ignored = "") =>
  ask(
    "matches",
    `Does the company match this description? Ignore the people to contact${ignored}. ${goal}`,
  );
const answer = (goal) => {
  const { value_type, ...open } = ask("answer", goal);
  return open;
};
const contacts = (role) => ({
  name: "contacts",
  input_field: "domain",
  role,
  limit: 1,
  providers: ["hunter"],
});
const fit = (formula, params = {}) => ({
  use_examples: false,
  name: "fit",
  formula,
  depends_on: [],
  params,
});

const table = (
  fields = ["company", "domain", "count"],
  inputs = [
    { company: "Apple", domain: "apple.com", count: "300" },
    { company: "Box", domain: "box.com", count: "20" },
  ],
  columns = [],
) => ({
  fields,
  key_field: fields[0],
  columns: columns.map((name, i) => ({ id: i + 1, name })),
  rows: inputs.map((row, i) => ({ id: i + 1, inputs: row })),
});
const key = (provider, ...missing_prices) => ({ provider, missing_prices });
const WEB = [key("serper"), key("openai")];
/** Everything the page knows, by default with a key and a price for all services. */
const world = (change = {}) => {
  const t = change.table || table();
  return {
    table: t,
    read: fieldReader(t),
    keys: [key("pdl"), ...WEB],
    setup: { provider: "openai", model: "gpt-6-luna", test_mode: false },
    manage: true,
    ...change,
  };
};
const suggest = (goal, columns) => ({
  ...newPlan(goal),
  ...fromSuggestion({ columns }),
});
const definitions = (plan, w) =>
  JSON.parse(build(plan, w)).columns.map((c) => c.definition);
const rule = (plan, w) => definitions(plan, w).find((d) => d.name === "fit");
/** Changes the line at a position. */
const edit = (plan, i, change) => updateLine(plan, plan.lines[i].id, change);

const HOSPITALS = "Companies that sell to hospitals and are hiring salespeople";
const LOGISTICS = "logistics companies with 500+ employees not hiring";
const HEAD =
  "Find the head of sales at software companies with 50 to 200 employees";
const AMERICAN = "Companies in the US with over 100 employees";

// goal, what the server suggests, the lines, the rule in words, the formula
const GOALS = [
  [
    "companies with at least 200 employees",
    [EMPLOYEES, fit("employees >= minimum", { minimum: 200 })],
    ["Employees"],
    "at least 200 employees",
    "employees >= 200",
  ],
  [
    "SaaS companies in New York with over 100 employees",
    [
      EMPLOYEES,
      INDUSTRY,
      part("saas", "SaaS companies"),
      part("new_york", "in New York"),
      fit("employees > minimum and saas and new_york", { minimum: 100 }),
    ],
    ["Employees", "Industry", "Yes or no question", "Yes or no question"],
    "at least 101 employees, “SaaS companies”, “in New York”",
    "employees >= 101 and saas and new_york",
  ],
  [
    "companies backed by Y Combinator, based in Berlin and using Stripe",
    [
      LOCATION,
      part("backed_y_combinator", "backed by Y Combinator"),
      part("based_berlin", "based in Berlin"),
      part("using_stripe", "using Stripe"),
      fit("backed_y_combinator and based_berlin and using_stripe"),
    ],
    [
      "Location",
      "Yes or no question",
      "Yes or no question",
      "Yes or no question",
    ],
    "“backed by Y Combinator”, “based in Berlin”, “using Stripe”",
    "backed_y_combinator and based_berlin and using_stripe",
  ],
  [
    "startups using HubSpot",
    [part("using_hubspot", "startups using HubSpot"), fit("using_hubspot")],
    ["Yes or no question"],
    "“startups using HubSpot”",
    "using_hubspot",
  ],
  [
    HOSPITALS,
    [
      hiring(HOSPITALS),
      matches(HOSPITALS, " and its hiring"),
      fit("hiring and matches"),
    ],
    ["Hiring", "The rest of your goal"],
    "is hiring, matches the rest of your goal",
    "hiring and matches",
  ],
  [
    LOGISTICS,
    [
      EMPLOYEES,
      hiring(LOGISTICS),
      matches(LOGISTICS, " and its employee count and its hiring"),
      fit("employees >= minimum and not hiring and matches", { minimum: 500 }),
    ],
    ["Employees", "Hiring", "The rest of your goal"],
    "at least 500 employees, is not hiring, matches the rest of your goal",
    "employees >= 500 and not hiring and matches",
  ],
  ...[
    "companies using HubSpot",
    "agencies using Webflow or Framer",
    "barely hiring",
  ].map((goal) => [
    goal,
    [matches(goal), fit("matches")],
    ["Your goal"],
    "matches your goal",
    "matches",
  ]),
  [
    "fintech companies that raised over $10M",
    [
      FUNDING,
      INDUSTRY,
      part("fintech", "fintech companies"),
      part("raised_over_10m", "that raised over $10M"),
      fit("fintech and raised_over_10m"),
    ],
    ["Funding", "Industry", "Yes or no question", "Yes or no question"],
    "“fintech companies”, “that raised over $10M”",
    "fintech and raised_over_10m",
  ],
  [
    HEAD,
    [
      EMPLOYEES,
      INDUSTRY,
      contacts("head of sales"),
      matches(HEAD, " and its employee count"),
      fit("minimum <= employees <= maximum and matches", {
        minimum: 50,
        maximum: 200,
      }),
    ],
    ["Employees", "Industry", "The rest of your goal"],
    "50 to 200 employees, matches the rest of your goal",
    "employees >= 50 and employees <= 200 and matches",
  ],
  [
    AMERICAN,
    [
      EMPLOYEES,
      matches(AMERICAN, " and its employee count"),
      fit("employees > minimum and matches", { minimum: 100 }),
    ],
    ["Employees", "The rest of your goal"],
    "at least 101 employees, matches the rest of your goal",
    "employees >= 101 and matches",
  ],
  [
    "over 50 and under 200 employees",
    [
      EMPLOYEES,
      fit("minimum < employees < maximum", { minimum: 50, maximum: 200 }),
    ],
    ["Employees"],
    "51 to 199 employees",
    "employees >= 51 and employees <= 199",
  ],
  [
    "companies with under 100 employees",
    [EMPLOYEES, fit("employees < maximum", { maximum: 100 })],
    ["Employees"],
    "at most 99 employees",
    "employees <= 99",
  ],
  ["companies with employees", [EMPLOYEES], ["Employees"], "", undefined],
];
for (const [goal, columns, titles, words, formula] of GOALS)
  test(`the plan for “${goal}”`, () => {
    const plan = suggest(goal, columns);
    const seen = checkPlan(plan, world());
    assert.deepEqual(
      seen.lines.map((l) => l.title),
      titles,
    );
    assert.equal(seen.words, words);
    assert.deepEqual(seen.problems, []);
    assert.equal(rule(plan, world())?.formula, formula);
  });

for (const goal of [
  "What does this company sell?",
  "companies not using HubSpot",
])
  test(`“${goal}” has to be rewritten first`, () => {
    let plan = suggest(goal, [answer(goal)]);
    assert.match(checkPlan(plan, world()).problems[0], /Rewrite this/);
    assert.throws(() => build(plan, world()));
    plan = edit(plan, 0, { question: "Does this company use HubSpot?" });
    // Nobody knows yet whether yes or no is the good answer.
    assert.match(checkPlan(plan, world()).problems[0], /how it counts/);
    plan = edit(plan, 0, { count: "no" });
    const seen = checkPlan(plan, world());
    assert.deepEqual(seen.problems, []);
    assert.equal(seen.words, "does not use HubSpot");
    assert.equal(rule(plan, world()).formula, "not uses_hubspot");
  });

test("the rest of the goal can be replaced with separate questions", () => {
  let plan = suggest(HOSPITALS, GOALS[4][1]);
  plan = replaceLine(plan, plan.lines[1].id);
  assert.deepEqual(
    plan.lines.map((l) => l.question),
    [plan.lines[0].question, ""],
  );
  assert.match(checkPlan(plan, world()).problems[0], /Write the question/);
  plan = edit(plan, 1, { question: "Does this company sell to hospitals?" });
  const seen = checkPlan(plan, world());
  assert.equal(seen.words, "is hiring, sells to hospitals");
  assert.equal(seen.formula, "hiring and sells_to_hospitals");
});

test("finding people is left out, and said", () => {
  assert.deepEqual(suggest(HEAD, GOALS[10][1]).left, ["head of sales"]);
});

test("a part of the rule that is not understood is kept until the person removes it", () => {
  for (const [formula, extra] of [
    ["employees >= 5 or matches", "employees >= 5 or matches"],
    ["matches and employees == minimum", "employees == 7"],
    ["matches and other", "other"],
    ["matches and employees", "employees"],
    ["matches and contacts", "contacts"],
    ["matches and 5 < employees > 3", "5 < employees > 3"],
    ["matches and employees > other", "employees > other"],
  ]) {
    const plan = suggest("x y z", [
      EMPLOYEES,
      matches("x y z"),
      contacts("CEO"),
      fit(formula, { minimum: 7 }),
    ]);
    assert.deepEqual(plan.extra, [extra]);
    assert.match(checkPlan(plan, world()).problems.join(), /could not be/);
    assert.deepEqual(checkPlan({ ...plan, extra: [] }, world()).problems, []);
  }
});

test("a rule can hold numbers without names for them", () => {
  const plan = suggest("x", [
    EMPLOYEES,
    fit("5 <= employees and employees < 9"),
  ]);
  assert.equal(
    checkPlan(plan, world()).formula,
    "employees >= 5 and employees <= 8",
  );
});

test("a yes or no answer in the rule must be yes, and with not it must be no", () => {
  const plan = suggest(LOGISTICS, GOALS[5][1]);
  assert.deepEqual(
    plan.lines.map((l) => l.count),
    ["show", "no", "yes"],
  );
});

test("a question becomes words that read well", () => {
  for (const [question, yes, no] of [
    [
      "Does this company sell to hospitals?",
      "sells to hospitals",
      "does not sell to hospitals",
    ],
    ["does the company have a shop?", "has a shop", "does not have a shop"],
    [
      "Does this company supply banks?",
      "supplies banks",
      "does not supply banks",
    ],
    ["Does it focus on Asia?", "focuses on Asia", "does not focus on Asia"],
    [
      "Does this company employ nurses?",
      "employs nurses",
      "does not employ nurses",
    ],
    [
      "Is this company based in Berlin?",
      "is based in Berlin",
      "is not based in Berlin",
    ],
    [
      "Has the company raised money?",
      "has raised money",
      "has not raised money",
    ],
    // A wrong guess would read badly, so these keep the person's words.
    [
      "Does this company currently sell shoes?",
      "“Does this company currently sell shoes?” is yes",
      "“Does this company currently sell shoes?” is no",
    ],
    [
      "Is it big? And old?",
      "“Is it big? And old?” is yes",
      "“Is it big? And old?” is no",
    ],
  ]) {
    assert.equal(phrase(question, "yes"), yes);
    assert.equal(phrase(question, "no"), no);
  }
});

test("only a yes or no question can be sent, unless the server wrote it", () => {
  const asked = (question) =>
    checkPlan(edit(addLine(newPlan(""), "ask"), 0, { question }), world())
      .problems;
  assert.match(asked("")[0], /Write the question/);
  assert.match(asked("   ")[0], /Write the question/);
  assert.match(asked("What does it sell?")[0], /yes or no question/);
  assert.match(asked("sells software")[0], /yes or no question/);
  assert.match(asked("Does it use {{name}}?")[0], /\{\{/);
  assert.match(asked("Is it " + "a".repeat(1500))[0], /1,500/);
  assert.deepEqual(asked("Does it sell “software” – ü 🎉\nto banks?"), []);
});

test("numbers in a file", () => {
  const read = (...values) => readNumbers(values);
  assert.deepEqual(read("300", " 7 ", "", null, "1.5", "-2", "1e3"), {
    filled: 5,
    way: "input",
    unread: 0,
    example: undefined,
    samples: ["300", "7", "1.5"],
  });
  for (const value of ["1,200", "$40", "007", "€1,200.50", "50%"]) {
    const found = read(value, "3");
    assert.deepEqual([found.way, found.unread], ["calculated", 0], value);
  }
  for (const value of [
    "51-200",
    "200+",
    "1.5k",
    "~50",
    "1 200",
    "many",
    "1,20",
    "+5",
    "5.",
    ".5",
    "$ 40",
    "NaN",
    "1e999",
    "9".repeat(40) + ",000",
  ]) {
    const found = read(value, "3");
    assert.deepEqual([found.unread, found.example], [1, value], value);
  }
});

const file = (field, ...values) =>
  table(
    ["Company Domain", field],
    values.map((v, i) => ({ "Company Domain": `a${i}.com`, [field]: v })),
  );
const employees = () =>
  suggest("companies with at least 200 employees", GOALS[0][1]);

test("a field that looks like the fact is used, because it is free", () => {
  for (const name of [
    "Employee Count",
    "headcount",
    "Staff",
    "# Employees",
    "company_size",
  ]) {
    const w = world({ table: file(name, "300", "40", "300"), keys: [] });
    const seen = checkPlan(employees(), w);
    assert.deepEqual(seen.problems, [], name);
    assert.deepEqual(
      [seen.lines[0].place, seen.lines[0].field],
      ["file", name],
    );
    assert.deepEqual(seen.lines[0].samples, ["300", "40"]);
    assert.deepEqual(definitions(employees(), w), [
      {
        name: "employees",
        source: "input",
        input_field: name,
        prompt: "Employee count",
        value_type: "number",
      },
      { name: "fit", formula: "employees >= 200" },
    ]);
  }
});

test("a field about something else is not used", () => {
  for (const name of [
    "count",
    "Employee growth",
    "Employees LinkedIn URL",
    "Employee email",
  ])
    assert.notEqual(
      checkPlan(employees(), world({ table: file(name, "3") })).lines[0].place,
      "file",
      name,
    );
  const funding = suggest("x", [FUNDING]);
  for (const name of ["Last funding date", "Funding stage", "Funding rounds"])
    assert.notEqual(
      checkPlan(funding, world({ table: file(name, "2021") })).lines[0].place,
      "file",
      name,
    );
});

test("written numbers are worked out by a free calculated column", () => {
  const w = world({
    table: file("Employee Count", "1,200", "$40", " 7 ", "51-200", "8"),
    keys: [],
  });
  const seen = checkPlan(employees(), w);
  assert.deepEqual(definitions(employees(), w)[0], {
    name: "employees",
    formula: "{{Employee Count}}",
    value_type: "number",
  });
  assert.match(
    seen.lines[0].notes.join(" "),
    /1 of 5 values, such as 51-200, cannot be read as a number and stays blank/,
  );
  assert.deepEqual([seen.free, seen.paid], [1, 0]);
});

test("a field that is mostly unreadable is not chosen for them, but can be", () => {
  const w = world({ table: file("Employee Count", "1-10", "11-50", "8") });
  const seen = checkPlan(employees(), w);
  assert.equal(seen.lines[0].place, "data");
  assert.match(
    seen.lines[0].notes.join(" "),
    /“Employee Count” was not chosen.*2 of 3 values/,
  );
  const chosen = edit(employees(), 0, {
    where: "file",
    field: "Employee Count",
  });
  assert.deepEqual(checkPlan(chosen, w).problems, []);
  assert.equal(definitions(chosen, w)[0].formula, "{{Employee Count}}");
});

test("a field name that a formula cannot hold is refused with the reason", () => {
  for (const name of ["Employee {Count}", "secret.employees", " Employees"]) {
    const chosen = edit(employees(), 0, { where: "file", field: name });
    const w = (...values) => world({ table: file(name, ...values) });
    assert.match(checkPlan(chosen, w("1,200")).problems[0], /name/);
    // Plain numbers do not need a formula.
    assert.deepEqual(checkPlan(chosen, w("1200")).problems, []);
  }
});

test("text from the file", () => {
  const plan = suggest("x", [INDUSTRY]);
  const w = world({ table: file("Industry", "Banking", "Retail"), keys: [] });
  assert.deepEqual(definitions(plan, w), [
    {
      name: "industry_2",
      source: "input",
      input_field: "Industry",
      prompt: "Industry",
      value_type: "string",
    },
  ]);
});

test("the website field is guessed from its name and its values", () => {
  const site = (fields, row, plan = newPlan("")) =>
    checkPlan(plan, world({ table: table(fields, [row]) })).site;
  assert.equal(
    site(["company", "domain"], { company: "A", domain: "a.com" }),
    "domain",
  );
  assert.equal(
    site(["Site", "Website"], { Site: "London", Website: "https://a.com/x" }),
    "Website",
  );
  assert.equal(
    site(["LinkedIn URL", "Web"], {
      "LinkedIn URL": "https://linkedin.com/company/a",
      Web: "a.com",
    }),
    "Web",
  );
  assert.equal(
    site(["company", "city"], { company: "Acme Inc", city: "Rome" }),
    "",
  );
  assert.equal(
    site(
      ["a", "domain"],
      { a: "b.com", domain: "a.com" },
      { ...newPlan(""), site: "a" },
    ),
    "a",
  );
});

test("websites are told from other text", () => {
  for (const v of [
    "a.com",
    "https://www.a.co.uk/about?x=1",
    " A.com ",
    "a.com:80",
    "münchen.de",
  ])
    assert.ok(isWebsite(v), v);
  for (const v of [
    "",
    null,
    "Acme Inc",
    "acme",
    "ftp://a.com",
    "me@a.com",
    "https://u@a.com",
    "1.2.3.4",
    "a..com",
  ])
    assert.ok(!isWebsite(v), String(v));
});

test("without a website only the file can be used", () => {
  const w = world({
    table: table(["company", "staff"], [{ company: "Acme Inc", staff: "5" }]),
  });
  const plan = suggest(LOGISTICS, GOALS[5][1]);
  const seen = checkPlan(plan, w);
  assert.equal(seen.site, "");
  assert.equal(seen.lines[0].place, "file");
  assert.deepEqual(
    seen.lines[0].places.map((p) => !p.off),
    [true, false, false],
  );
  assert.equal(seen.problems.length, 1);
  assert.match(seen.problems[0], /^Lines 2 and 3: .*website/);
});

test("company data asks only the services that work", () => {
  const only = (keys, column = EMPLOYEES) =>
    definitions(suggest("x", [column]), world({ keys }))[0];
  assert.deepEqual(only([key("pdl")]), {
    name: "employees",
    prompt: "Employee count",
    input_field: "domain",
    value_type: "number",
    waterfall: ["pdl"],
  });
  assert.deepEqual(only([key("pdl"), ...WEB]).waterfall, ["pdl", "web"]);
  for (const [column, type] of [
    [FUNDING, "number"],
    [INDUSTRY, "string"],
    [LOCATION, "string"],
  ]) {
    const sent = only([key("pdl")], column);
    assert.deepEqual([sent.waterfall, sent.value_type], [["pdl"], type]);
  }
  const all = [
    key("pdl"),
    key("hunter", "hunter.contacts"),
    key("apollo", "apollo.contact"),
  ];
  // Apollo only when a person asks for it, also with an Apollo key.
  assert.deepEqual(only(all).waterfall, ["hunter", "pdl"]);
  assert.deepEqual(only(all, FUNDING).waterfall, ["pdl"]);
  assert.deepEqual(only(all, INDUSTRY).waterfall, ["hunter", "pdl"]);
  assert.deepEqual(only(all, LOCATION).waterfall, ["hunter", "pdl"]);
});

test("an Apollo key alone is not company data", () => {
  const w = world({ keys: [key("apollo", "apollo.contact"), ...WEB] });
  const plan = suggest("x", [EMPLOYEES]);
  assert.match(checkPlan(plan, w).lines[0].places[1].off, /People Data Labs/);
  assert.equal(definitions(plan, w)[0].source, "web");
});

test("without company data a fact comes from the web, with proof", () => {
  const w = world({ keys: [...WEB] });
  assert.deepEqual(definitions(suggest("x", [EMPLOYEES]), w)[0], {
    name: "employees",
    source: "web",
    prompt: "Employee count",
    input_field: "domain",
    value_type: "number",
    checker: true,
  });
});

test("without keys each line says which key is missing", () => {
  const plan = suggest(LOGISTICS, GOALS[5][1]);
  const owner = checkPlan(plan, world({ keys: [] }));
  // The same reason is said once, for all its lines.
  assert.equal(owner.problems.length, 1);
  assert.match(
    owner.problems[0],
    /^Lines 1, 2 and 3: .*Serper or You\.com.*OpenAI, Anthropic or Adaption/,
  );
  assert.equal(owner.toKeys, true);
  assert.match(owner.lines[0].places[1].off, /People Data Labs/);
  assert.match(owner.problems[0], /Keys page/);
  assert.doesNotMatch(owner.problems.join(), /apollo|hunter|owner/i);
  const member = checkPlan(plan, world({ keys: [], manage: false }));
  assert.match(member.problems[0], /Ask a workspace owner/);
  assert.equal(member.toKeys, false);
  assert.throws(() => build(plan, world({ keys: [] })));
});

test("a key without a price cannot be used, and the reason says so", () => {
  const w = world({
    keys: [key("pdl", "pdl"), key("serper", "serper"), key("openai", "a", "b")],
  });
  const seen = checkPlan(employees(), w);
  assert.match(seen.problems[0], /Serper.*no price/);
  assert.match(seen.problems[0], /OpenAI.*no price/);
  assert.match(seen.lines[0].places[1].off, /People Data Labs.*no price/);
  // Another part of a service without a price does not matter here.
  const page = world({ keys: [key("youcom", "youcom.page"), key("openai")] });
  assert.deepEqual(checkPlan(employees(), page).problems, []);
});

test("a second search key without a price is named", () => {
  const w = world({ keys: [...WEB, key("youcom", "youcom")] });
  assert.match(checkPlan(employees(), w).warnings.join(), /You\.com/);
  assert.deepEqual(checkPlan(employees(), w).problems, []);
  const free = edit(employees(), 0, { where: "file", field: "count" });
  assert.deepEqual(checkPlan(free, w).warnings, []);
});

test("another AI provider needs a model name", () => {
  const w = world({ keys: [key("serper"), key("anthropic")] });
  let plan = suggest("startups using HubSpot", GOALS[3][1]);
  let seen = checkPlan(plan, w);
  assert.deepEqual(seen.ai, {
    providers: ["anthropic"],
    provider: "anthropic",
    model: "",
  });
  assert.match(seen.problems[0], /model/);
  plan = { ...plan, ai: { model: " model-x " } };
  assert.deepEqual(checkPlan(plan, w).problems, []);
  const [sent] = definitions(plan, w);
  assert.deepEqual([sent.provider, sent.model], ["anthropic", "model-x"]);
  // With the server's own provider both are left out.
  const [own] = definitions(plan, world());
  assert.deepEqual([own.provider, own.model], [undefined, undefined]);
  // Company data does not wait for the model. It only cannot go on to the web.
  const data = world({ keys: [key("pdl"), key("serper"), key("anthropic")] });
  assert.deepEqual(definitions(suggest("x", [EMPLOYEES]), data)[0].waterfall, [
    "pdl",
  ]);
});

test("test mode needs no keys and sends the server's own list", () => {
  const setup = { provider: "openai", model: "gpt-6-luna", test_mode: true };
  const w = world({ keys: [], setup });
  const plan = suggest(LOGISTICS, GOALS[5][1]);
  const seen = checkPlan(plan, w);
  assert.deepEqual(seen.problems, []);
  assert.deepEqual(seen.warnings, []);
  assert.deepEqual(definitions(plan, w)[0].waterfall, EMPLOYEES.waterfall);
});

test("a key that was added later makes the same line work", () => {
  const plan = employees();
  assert.equal(checkPlan(plan, world({ keys: [] })).problems.length, 1);
  assert.equal(
    checkPlan(plan, world({ keys: [key("pdl")] })).lines[0].place,
    "data",
  );
  assert.equal(checkPlan(plan, world({ keys: WEB })).lines[0].place, "web");
});

test("names never clash with the file, other columns or each other", () => {
  const w = world({
    table: table(
      ["domain", "employees", "Fit"],
      [{ domain: "a.com", employees: "5", Fit: "" }],
      ["matches"],
    ),
  });
  const plan = suggest(LOGISTICS, GOALS[5][1]);
  assert.deepEqual(
    definitions(plan, w).map((d) => d.name),
    ["employees_2", "hiring", "matches_2", "fit_2"],
  );
  assert.equal(
    checkPlan(plan, w).formula,
    "employees_2 >= 500 and not hiring and matches_2",
  );
});

test("names are simple and never a reserved word", () => {
  const named = (...questions) => {
    let plan = newPlan("");
    for (const question of questions) {
      plan = addLine(plan, "ask");
      plan = edit(plan, plan.lines.length - 1, { question });
    }
    return checkPlan(plan, world()).lines.map((l) => l.name);
  };
  assert.deepEqual(
    named(
      "Is it in?",
      "Does it sell cafés 24/7?",
      "Does it sell cafés 24/7?",
      "Is it 日本?",
      "Is it true?",
    ),
    ["in_2", "sells_cafes_24_7", "sells_cafes_24_7_2", "question", "true_2"],
  );
  assert.ok(
    named("Does this company " + "sell shoes ".repeat(30) + "?")[0].length <=
      63,
  );
});

test("a typed name is checked before it is sent", () => {
  const problem = (name) =>
    checkPlan(edit(suggest(HOSPITALS, GOALS[4][1]), 0, { name }), world())
      .problems[0];
  assert.equal(problem("hiring_now"), undefined);
  assert.match(problem("hiring now"), /letters, numbers and _/);
  assert.match(problem("1st"), /starting with a letter/);
  assert.match(problem("class"), /cannot be used/);
  assert.match(problem("domain"), /already/);
  // A worked out name makes room for a typed one, but two typed ones clash.
  assert.equal(problem("matches"), undefined);
  let twice = suggest(HOSPITALS, GOALS[4][1]);
  twice = edit(edit(twice, 0, { name: "same" }), 1, { name: "Same" });
  assert.match(checkPlan(twice, world()).problems[0], /already/);
  assert.match(problem("a".repeat(64)), /63/);
});

test("limits of a number line", () => {
  const limits = (low, high) =>
    checkPlan(edit(employees(), 0, { low, high }), world());
  assert.match(limits("200", "50").problems[0], /at least.*at most/i);
  assert.match(limits("x", "").problems[0], /number/);
  assert.equal(limits("50", "50").words, "exactly 50 employees");
  assert.equal(limits("1000", "").words, "at least 1,000 employees");
  assert.equal(limits("0", "").formula, "employees >= 0");
  assert.equal(limits("", "").formula, "");
  const funding = edit(suggest("x", [FUNDING]), 0, {
    low: "10000000",
    high: "",
  });
  assert.equal(
    checkPlan(funding, world()).words,
    "at least $10,000,000 raised",
  );
});

test("nothing that counts means no fit column", () => {
  const plan = edit(employees(), 0, { low: "", high: "" });
  assert.deepEqual(
    definitions(plan, world()).map((d) => d.name),
    ["employees"],
  );
});

test("a rule that is too long is refused before it is sent", () => {
  let plan = newPlan("");
  for (let i = 0; i < 40; i++) {
    plan = addLine(plan, "ask");
    plan = edit(plan, i, { question: `Does it sell thing ${i}?`, count: "no" });
  }
  assert.match(
    checkPlan(plan, world()).problems.at(-1),
    /Too many lines count/,
  );
});

test("an empty plan cannot be used", () => {
  assert.match(checkPlan(newPlan("x"), world()).problems[0], /Add a line/);
});

test("lines can be added and removed, each fact once", () => {
  let plan = addLine(employees(), "location");
  assert.deepEqual(
    plan.lines.map((l) => l.kind),
    ["employees", "location"],
  );
  assert.equal(addLine(plan, "location").lines.length, 2);
  plan = removeLine(plan, plan.lines[0].id);
  assert.deepEqual(
    plan.lines.map((l) => l.kind),
    ["location"],
  );
});

test("paid and free lines are counted", () => {
  const w = world({ table: file("Employee Count", "5") });
  const seen = checkPlan(suggest(LOGISTICS, GOALS[5][1]), w);
  assert.deepEqual([seen.free, seen.paid], [1, 2]);
});

test("what is sent stays the same when the server reads it as YAML", () => {
  const question = "Is it\u2028a \u007f \u0085 \ufeff shop?";
  const plan = edit(addLine(newPlan(""), "ask"), 0, { question });
  const text = build(plan, world());
  assert.doesNotMatch(text, /[\u007f-\u009f\u2028\u2029\ufeff]/);
  assert.equal(JSON.parse(text).columns[0].definition.prompt, question);
});

test("a second model that checks proof and has no key is named", () => {
  const columns = [
    { name: "old", definition: { checker_provider: "adaption" } },
    { name: "hiring", definition: { checker_provider: "anthropic" } },
    { name: "saas", definition: { checker_provider: "anthropic" } },
    { name: "fit", definition: null },
  ];
  const named = (keys) =>
    missingCheckers(columns, ["hiring", "saas", "fit"], keys);
  assert.deepEqual(named([key("openai")]), ["anthropic"]);
  assert.deepEqual(named([key("anthropic")]), []);
});

test("a profile, a logo or a careers page is not the company's website", () => {
  const site = (rows) =>
    checkPlan(newPlan(""), world({ table: table(Object.keys(rows[0]), rows) }))
      .site;
  for (const [field, host] of [
    ["LinkedIn URL", "www.linkedin.com/company"],
    ["Company", "linkedin.com/company"],
    ["Crunchbase URL", "crunchbase.com/organization"],
    ["Twitter URL", "x.com"],
    ["Logo URL", "logo.clearbit.com"],
    ["Picture", "cdn.example.com"],
    ["Careers site", "jobs.example.com"],
  ])
    assert.equal(
      site([
        { [field]: `https://${host}/a` },
        { [field]: `https://${host}/b` },
      ]),
      "",
      field,
    );
  assert.equal(site([{ Company: "a.com" }, { Company: "b.com" }]), "Company");
  assert.equal(site([{ "Email domain": "a.com" }]), "Email domain");
  assert.equal(site([{ LinkedInUrl: "a.com" }]), "");
});

test("only a field about the number itself is chosen", () => {
  const chosen = (column, ...fields) => {
    const rows = [
      Object.fromEntries(["Domain", ...fields].map((f) => [f, "7"])),
    ];
    const seen = checkPlan(
      suggest("x", [column]),
      world({ table: table(["Domain", ...fields], rows) }),
    ).lines[0];
    return (seen.place === "file" && seen.field) || undefined;
  };
  assert.equal(
    chosen(EMPLOYEES, "Revenue per employee", "Employee Count"),
    "Employee Count",
  );
  for (const name of [
    "Revenue per employee",
    "Employee cost",
    "Employee turnover",
    "Employee satisfaction score",
    "Target employees",
    "Remote employees",
  ])
    assert.equal(chosen(EMPLOYEES, name), undefined, name);
  for (const name of [
    "Number of employees",
    "Employees (LinkedIn)",
    "num_employees",
    "Total headcount",
    "Company size",
    "Team Size",
    "NumberOfEmployees",
    "employeeCount",
    "Full-time employees",
    "Employees on LinkedIn",
  ])
    assert.equal(chosen(EMPLOYEES, name), name);
  assert.equal(chosen(FUNDING, "Total Funding (USD)"), "Total Funding (USD)");
  assert.equal(
    chosen(FUNDING, "Total funding to date"),
    "Total funding to date",
  );
  assert.equal(chosen(FUNDING, "totalFunding"), "totalFunding");
  assert.equal(chosen(INDUSTRY, "Industry Group"), "Industry Group");
  for (const name of ["Country/Region", "BillingCountry", "HQ State"])
    assert.equal(chosen(LOCATION, name), name);
  assert.equal(chosen(FUNDING, "Funding ($M)"), undefined);
  assert.equal(chosen(LOCATION, "Budget allocation"), undefined);
  assert.equal(chosen(LOCATION, "HQ Country"), "HQ Country");
});

test("funding from a file says that it has to be in dollars", () => {
  const w = world({ table: file("Funding", "€12,000,000") });
  const seen = checkPlan(suggest("x", [FUNDING]), w);
  assert.match(seen.lines[0].notes.join(" "), /US dollars/);
});

test("an edited question never keeps the words of the old one", () => {
  const whole = suggest("banks", [matches("banks"), fit("matches")]);
  const question =
    "Does the company match this description? It is based in Berlin";
  assert.equal(
    checkPlan(edit(whole, 0, { question }), world()).words,
    `“${question}” is yes`,
  );
  const hires = suggest(HOSPITALS, GOALS[4][1]);
  const other = hires.lines[0].question.replace(/goal\? .*/, "goal? Nurses");
  assert.doesNotMatch(
    checkPlan(edit(hires, 0, { question: other }), world()).words,
    /is hiring,/,
  );
});

test("a renamed question gets a name of its own", () => {
  const plan = edit(suggest("banks", [matches("banks"), fit("matches")]), 0, {
    question: "Is this company a bank?",
  });
  assert.equal(checkPlan(plan, world()).lines[0].name, "a_bank");
});

test("words that are not verbs stay as they were typed", () => {
  for (const rest of [
    "no longer sell shoes",
    "never sell shoes",
    "often sell shoes",
    "now sell shoes",
    "just sell shoes",
  ])
    assert.equal(
      phrase(`Does this company ${rest}?`, "yes"),
      `“Does this company ${rest}?” is yes`,
    );
  assert.match(phrase("Does it have, or plan, a shop?", "yes"), /^“Does it/);
  assert.equal(phrase("Is it not hiring?", "no"), "“Is it not hiring?” is no");
});

test("a service that does not have a fact is not asked for it", () => {
  const plan = suggest("x", [FUNDING]);
  const w = world({ keys: [key("hunter"), ...WEB] });
  const seen = checkPlan(plan, w);
  assert.deepEqual([seen.lines[0].place, seen.problems], ["web", []]);
  assert.match(seen.lines[0].places[1].off, /Your company data services/);
  assert.match(
    checkPlan(edit(plan, 0, { where: "data" }), w).problems[0],
    /Your company data services/,
  );
});

test("each line says whether it costs money", () => {
  const t = file("Employee Count", "5");
  const plan = addLine(suggest(LOGISTICS, GOALS[5][1]), "industry");
  const cost = (change) =>
    checkPlan(plan, world({ table: t, ...change })).lines.map((l) => l.paid);
  assert.deepEqual(cost(), [false, true, true, true]);
  const seen = checkPlan(plan, world({ table: t }));
  assert.deepEqual([seen.free, seen.paid], [1, 3]);
  const setup = { provider: "openai", model: "m", test_mode: true };
  assert.deepEqual(cost({ setup }), [false, false, false, false]);
});

test("yes or no questions are always checked for proof", () => {
  const [sent] = definitions(suggest("x y", [matches("x y")]), world());
  assert.deepEqual(sent, {
    name: "matches",
    source: "web",
    prompt: sent.prompt,
    input_field: "domain",
    value_type: "bool",
    checker: true,
  });
});

test("company data that can go on to the web carries the chosen model", () => {
  const w = world({ keys: [key("pdl"), key("serper"), key("anthropic")] });
  const plan = { ...suggest("x", [EMPLOYEES]), ai: { model: "m" } };
  const [sent] = definitions(plan, w);
  assert.deepEqual(sent.waterfall, ["pdl", "web"]);
  assert.deepEqual([sent.provider, sent.model], ["anthropic", "m"]);
  // And a fact from the web cannot do without it.
  const web = edit({ ...plan, ai: {} }, 0, { where: "web" });
  assert.match(checkPlan(web, w).problems[0], /model/);
});

test("the price warning also counts company data that goes on to the web", () => {
  const w = world({ keys: [key("pdl"), ...WEB, key("youcom", "youcom")] });
  assert.match(checkPlan(suggest("x", [EMPLOYEES]), w).warnings[0], /You\.com/);
});

test("test mode sends the list from the suggestion, also a new one", () => {
  const setup = { provider: "openai", model: "m", test_mode: true };
  const plan = suggest("x", [{ ...EMPLOYEES, waterfall: ["pdl", "web"] }]);
  assert.deepEqual(definitions(plan, world({ setup }))[0].waterfall, [
    "pdl",
    "web",
  ]);
});

test("exactly half unreadable is still chosen", () => {
  const w = world({ table: file("Employee Count", "1-10", "8") });
  assert.equal(checkPlan(employees(), w).lines[0].place, "file");
});

test("a field that was removed from the table has to be chosen again", () => {
  const plan = edit(employees(), 0, { where: "file", field: "gone" });
  assert.match(checkPlan(plan, world()).problems[0], /Choose a field/);
});

test("the page asks about the country when no line does", () => {
  const over = [EMPLOYEES, fit("employees > minimum", { minimum: 100 })];
  const missed = (goal, columns = over) =>
    checkPlan({ ...suggest(goal, columns), asked: goal }, world()).missed;
  for (const goal of [
    "Companies in the US with over 100 employees",
    "companies in the us with over 100 employees",
    "US companies with over 100 employees",
    "us-based companies with over 100 employees",
    "us companies with over 100 employees",
    "companies with at least 200 employees, us",
    "companies with at least 200 employees (us)",
    "us business with over 50 employees",
    "us headquarters with over 50 employees",
    "companies from the us with over 50 employees",
    "find us startups with over 100 employees that are us firms",
    "Tell us US companies with over 100 employees",
  ])
    assert.equal(missed(goal), true, goal);
  for (const goal of [
    "companies with over 100 employees",
    "Tell us companies with over 100 employees",
    "help us companies with over 100 employees",
    "find us companies with over 100 employees",
    "companies that sell to us with over 100 employees",
    "companies that work with us and have over 100 employees",
    "companies like us with over 100 employees",
    "business software companies with over 100 employees",
  ])
    assert.equal(missed(goal), false, goal);
});

test("any line that names the country is enough, except hiring", () => {
  const missed = (goal, ...columns) =>
    checkPlan({ ...suggest(goal, columns), asked: goal }, world()).missed;
  const based = "fintech startups based in us using Stripe";
  assert.equal(
    missed(
      based,
      part("fintech", "fintech startups"),
      part("based_us", "based in us"),
      fit("fintech and based_us"),
    ),
    false,
  );
  // The whole goal in one question holds it too, until it is replaced.
  const rest = [
    EMPLOYEES,
    matches(AMERICAN, " and its employee count"),
    fit("employees > minimum and matches", { minimum: 100 }),
  ];
  assert.equal(missed(AMERICAN, ...rest), false);
  let split = { ...suggest(AMERICAN, rest), asked: AMERICAN };
  split = replaceLine(split, split.lines[1].id);
  assert.equal(checkPlan(split, world()).missed, true);
  const small = "us startups with over 50 staff";
  assert.equal(missed(small, matches(small), fit("matches")), false);
  // These jobs may be anywhere, so the page asks instead of claiming.
  const jobs = "Companies hiring US engineers";
  assert.equal(missed(jobs, hiring(jobs), fit("hiring")), true);
  for (const question of [
    "Is this company based in the United States?",
    "Is it an american company?",
    "Is it in the USA?",
    "Is it a U.S. company?",
  ]) {
    let plan = { ...suggest(jobs, [hiring(jobs), fit("hiring")]), asked: jobs };
    plan = edit(addLine(plan, "ask"), 1, { question });
    assert.equal(checkPlan(plan, world()).missed, false, question);
  }
});

test("reasons about other places say so on a line that works", () => {
  const nowhere = world({ table: file("Employees", "120", "80") });
  let [line] = checkPlan({ ...employees(), site: "" }, nowhere).lines;
  assert.deepEqual([line.place, line.problems], ["file", []]);
  assert.equal(
    elsewhere(line),
    "Company data and the web cannot be used: they need a field with the company’s website.",
  );
  const keyless = world({
    table: file("Employees", "120", "80"),
    keys: [],
  });
  [line] = checkPlan(employees(), keyless).lines;
  assert.deepEqual([line.place, line.problems], ["file", []]);
  assert.match(
    elsewhere(line),
    /^Company data and the web cannot be used: Company data needs/,
  );
  // Nothing is said about places that work, or twice about the line itself.
  assert.equal(elsewhere(checkPlan(employees(), world()).lines[0]), "");
  const chosen = edit({ ...employees(), site: "" }, 0, { where: "web" });
  [line] = checkPlan(chosen, nowhere).lines;
  assert.equal(line.problems.length, 1);
  assert.equal(elsewhere(line), "");
});

/** A server whose table and answers a test decides. `kept` is what the plan knows. */
function saving({ sent, names = ["employees", "fit"], look, send }) {
  const kept = [...(sent || [])];
  return {
    kept,
    done: savePlan({
      names,
      sent,
      send,
      look: async () => ({ columns: look().map((name) => ({ name })) }),
      remember: (names) => kept.push(names),
      forget: (names) => kept.splice(kept.lastIndexOf(names), 1),
    }),
  };
}
const fails = (message) => async () => {
  throw new Error(message);
};
const TAKEN = "Choose distinct column names not already in the table";

test("a slow save that finishes after the second look is not saved twice", async () => {
  const plan = ["employees", "fit"];
  let columns = [];
  // The first try got no answer, and nothing is there yet.
  const first = saving({
    look: () => columns,
    send: fails("Request failed (504)"),
  });
  await assert.rejects(first.done, /Something went wrong/);
  assert.deepEqual(first.kept, [plan]);
  // The second look finds nothing, and then the first try finishes.
  const second = saving({
    sent: first.kept,
    look: () => columns,
    send: async () => {
      columns = plan;
      throw new Error(TAKEN);
    },
  });
  assert.deepEqual(await second.done, { names: plan, earlier: true });
});

test("a plan that was changed after a lost answer is not saved next to it", async () => {
  let columns = [];
  const { done } = saving({
    sent: [["employees", "fit"]],
    names: ["staff", "fit"],
    look: () => columns,
    send: async () => {
      columns = ["employees", "fit"];
      throw new Error(TAKEN);
    },
  });
  assert.deepEqual(await done, { names: ["employees", "fit"], earlier: true });
});

test("a saved plan is recognised however its answer was lost", async () => {
  const plan = ["employees", "fit"];
  const lost = saving({ look: () => plan, send: fails("Failed to fetch") });
  assert.deepEqual(await lost.done, { names: plan });
  // Saved by the time of the next press, so nothing is sent.
  const again = saving({
    sent: [plan],
    look: () => plan,
    send: () => assert.fail("sent again"),
  });
  assert.deepEqual(await again.done, { names: plan, earlier: true });
  // Two tries without an answer, and the first of them was saved.
  let columns = [];
  const third = saving({
    sent: [plan, ["staff", "fit"]],
    names: ["staff", "fit"],
    look: () => columns,
    send: async () => {
      columns = plan;
      throw new Error(TAKEN);
    },
  });
  assert.deepEqual(await third.done, { names: plan, earlier: true });
});

test("an earlier try counts as saved only with all its columns", () => {
  const seen = { columns: [{ name: "fit" }, { name: "staff" }] };
  assert.equal(savedTry(seen), undefined);
  assert.equal(savedTry(seen, [["employees", "fit"]]), undefined);
  const tries = [
    ["employees", "fit"],
    ["staff", "fit"],
  ];
  assert.deepEqual(savedTry(seen, tries), ["staff", "fit"]);
});

test("only a name that someone else took is called that", async () => {
  const taken = (sent) =>
    saving({ sent, look: () => ["fit"], send: fails(TAKEN) }).done;
  await assert.rejects(taken(), /Someone just added/);
  // One of the names is not the whole plan.
  await assert.rejects(taken([["employees", "fit"]]), /Someone just added/);
  // Without a look at the table nobody knows, so no new names are offered.
  const blind = savePlan({
    names: ["fit"],
    send: fails(TAKEN),
    look: fails("Failed to fetch"),
    remember: () => {},
    forget: () => {},
  });
  await assert.rejects(blind, /could not be read again/);
  const refused = saving({ look: () => [], send: fails("Invalid recipe") });
  await assert.rejects(refused.done, /^Error: Invalid recipe$/);
  assert.deepEqual(refused.kept, []);
});

test("the names are known before the answer, and forgotten on a clear no", async () => {
  const plan = ["employees", "fit"];
  let answer;
  const slow = saving({
    look: () => [],
    send: () => new Promise((resolve) => (answer = resolve)),
  });
  // Someone who leaves now and comes back finds the plan by these names.
  assert.deepEqual(slow.kept, [plan]);
  answer();
  assert.deepEqual(await slow.done, { names: plan });
  // A refusal says nothing about an older try, which can still be saved.
  const refused = saving({
    sent: [plan],
    look: () => [],
    send: fails("Invalid recipe"),
  });
  await assert.rejects(refused.done, /Invalid recipe/);
  assert.deepEqual(refused.kept, [plan]);
  // A browser that says it in words nobody listed.
  const odd = saving({
    look: () => [],
    send: async () => {
      throw new TypeError("cancelled");
    },
  });
  await assert.rejects(odd.done, /cancelled/);
  assert.deepEqual(odd.kept, [plan]);
});

test("spaces that only look empty are read as the server reads them", () => {
  // An imported number may only have plain spaces around it.
  const odd = readNumbers(["300\u00a0", "250", "\u3000500"]);
  assert.deepEqual([odd.way, odd.unread], ["calculated", 0]);
  const mark = readNumbers(["\ufeff300", "250"]);
  assert.deepEqual([mark.way, mark.unread], ["calculated", 1]);
  assert.equal(readNumbers([" \t7\r\n", "8"]).way, "input");
  assert.equal(readNumbers(["\u00a0", ""]).filled, 0);
  assert.equal(readNumbers([" ".repeat(38) + "1,200", "8"]).unread, 1);
});

test("a plan never has more columns than the server takes", () => {
  let plan = newPlan("");
  for (let i = 0; i < 101; i++) plan = addLine(plan, "ask");
  plan.lines.forEach((l, i) => {
    plan = updateLine(plan, l.id, { question: `Is it ${i}?`, count: "show" });
  });
  assert.match(checkPlan(plan, world()).problems.join(), /100 lines/);
  plan = removeLine(plan, plan.lines[0].id);
  assert.deepEqual(checkPlan(plan, world()).problems, []);
});

test("a limit below zero is refused", () => {
  const plan = edit(employees(), 0, { low: "-5", high: "" });
  assert.match(checkPlan(plan, world()).problems[0], /0 or more/);
  const most = edit(employees(), 0, { low: "", high: "-5" });
  assert.match(checkPlan(most, world()).problems[0], /0 or more/);
});

test("without keys a line also points to the file, which is free", () => {
  const seen = checkPlan(employees(), world({ keys: [] }));
  assert.match(seen.lines[0].notes.join(" "), /a field in your file/);
});

test("the only search key without a price is explained once", () => {
  const w = world({ keys: [key("serper", "serper"), key("openai")] });
  const seen = checkPlan(employees(), w);
  assert.match(seen.problems[0], /Serper/);
  assert.deepEqual(seen.warnings, []);
});

test("a website field without websites is pointed out", () => {
  const plan = { ...employees(), site: "company" };
  assert.equal(checkPlan(plan, world()).siteless, true);
  assert.equal(checkPlan(employees(), world()).siteless, false);
});
