import assert from "node:assert/strict";
import test from "node:test";
import { heading } from "../app/lib/format.js";
import {
  contactColumn,
  contactWarnings,
  firstPlace,
  isSame,
  addOnce,
  canEmail,
  emailCheck,
  emailField,
  emailWarnings,
  freeName,
  isPeople,
  mailLink,
  nameProblem,
  peopleText,
  personColumn,
  personDetails,
  personWarnings,
  siteField,
  titleName,
  titleProblem,
} from "../app/lib/people.js";

const table = (fields = ["company", "domain"], columns = []) => ({
  fields,
  key_field: fields[0],
  columns: columns.map((name, id) => ({ id, name })),
});
const key = (provider, ...missing_prices) => ({ provider, missing_prices });
const jane = {
  name: "Jane Doe",
  title: "Head of Sales",
  email: "jane@acme.com",
  source: "hunter",
  confidence: 90,
  cost: "0.03",
};

test("the first free name counts fields and columns", () => {
  assert.equal(freeName("email_check", table()), "email_check");
  const used = table(["Email_Check"], ["email_check_2"]);
  assert.equal(freeName("email_check", used), "email_check_3");
  assert.equal(freeName("can_email", table(), ["can_email"]), "can_email_2");
  const long = "a".repeat(63);
  const next = freeName(long, table([long]));
  assert.deepEqual([next.length, next.slice(-2)], [63, "_2"]);
});

test("a name that cannot work is refused in plain words, with an idea", () => {
  const t = table(["company", "email"], ["fit"]);
  assert.equal(nameProblem("email_check", t), undefined);
  assert.match(nameProblem("", t), /Write a column name/);
  assert.match(nameProblem("Email check", t), /only letters.*“Email_check”/);
  assert.match(nameProblem("état", t), /“etat”/);
  assert.match(nameProblem("2nd", t), /“nd”/);
  assert.match(nameProblem("???", t), /starting with a letter\.$/);
  assert.match(nameProblem("a".repeat(64), t), /63 characters/);
  for (const word of ["in", "is", "not", "or", "True"])
    assert.match(nameProblem(word, t), new RegExp(`“${word}”.*“${word}_`));
  assert.match(nameProblem("FIT", t), /already has “FIT”.*“FIT_2”/);
  assert.match(nameProblem("Both", t, ["both"]), /need different names/);
});

test("the address field is guessed from its name", () => {
  assert.equal(
    emailField(table(["Mailing list", "Work E-mail"])),
    "Work E-mail",
  );
  assert.equal(emailField(table(["company", "Contact mail"])), "Contact mail");
  assert.equal(emailField(table()), "");
});

test("the two email requests", () => {
  assert.deepEqual(
    emailCheck({ name: "email_check_2", input_field: "Email" }),
    {
      name: "email_check_2",
      source: "reoon",
      input_field: "Email",
      prompt: "Does this email address work?",
    },
  );
  assert.deepEqual(canEmail("can_email_2", "email_check_2"), {
    name: "can_email_2",
    formula: 'email_check_2 != "invalid"',
  });
});

test("a missing key or price for checking addresses is a warning", () => {
  const warn = (keys, rest) =>
    emailWarnings({ keys, test_mode: false, manage: true, ...rest }).join(" ");
  assert.match(warn([]), /no Reoon key yet\. Add one on the Keys page/);
  assert.match(warn([], { manage: false }), /Ask a workspace owner/);
  assert.match(warn([key("reoon", "reoon")]), /no price for Reoon/);
  assert.equal(warn([key("reoon")]), "");
  assert.equal(warn([], { test_mode: true }), "");
  // The form works when the keys could not be read.
  assert.equal(warn(null), "");
});

test("what asking the web for a person may still need", () => {
  const warn = (keys, rest) =>
    personWarnings({
      keys,
      test_mode: false,
      manage: true,
      provider: "openai",
      ...rest,
    });
  assert.deepEqual(warn([key("serper"), key("openai")]), []);
  assert.deepEqual(warn([], { test_mode: true }), []);
  assert.deepEqual(warn(null), []);
  const none = warn([]);
  assert.equal(none.length, 2);
  assert.match(none[0], /Serper or You\.com/);
  assert.match(none[1], /may need a key for OpenAI/);
  assert.doesNotMatch(none.join(), /Hunter|Apollo/i);
  assert.match(
    warn([key("serper"), key("anthropic")]).join(),
    /key for Anthropic\. “The web”/,
  );
  assert.match(
    warn([key("serper"), key("youcom", "youcom"), key("openai")]).join(),
    /no price for You\.com, so the price of a run is not known/,
  );
  // Without another search service there is nobody to ask.
  assert.match(
    warn([key("youcom", "youcom"), key("openai")]).join(),
    /no price for You\.com\. .*no answers can be found/,
  );
  // This name is for reading pages, which this form does not do.
  const page = [key("youcom", "youcom.page"), key("openai")];
  assert.deepEqual(warn(page), []);
  // The server did not say which AI service it uses.
  assert.deepEqual(warn([key("serper")], { provider: undefined }), []);
});

test("a column is looked for before it is added again", async () => {
  const body = emailCheck({ name: "email_check", input_field: "Email" });
  const { name, source, ...definition } = body;
  const column = { name, source, definition };
  /** Each list and each answer in turn. Counts how often something was sent. */
  const run = async (wasLost, lists, answer) => {
    let sent = 0;
    const result = await addOnce({
      body,
      wasLost,
      list: async () => lists.shift() ?? assert.fail("could not be read"),
      send: async () => {
        sent++;
        if (answer) throw answer;
      },
    }).then(
      () => "added",
      (e) => (e.lost ? "lost" : e.message),
    );
    return [result, sent];
  };
  const no = (status, message = "No") =>
    Object.assign(new Error(message), { status });
  const dropped = new TypeError("Failed to fetch");
  assert.deepEqual(await run(false, []), ["added", 1]);
  // The answer was lost, and the column is there or not.
  assert.deepEqual(await run(false, [[column]], dropped), ["added", 1]);
  assert.deepEqual(await run(false, [[]], dropped), ["lost", 1]);
  assert.deepEqual(await run(false, [[]], no(504)), ["lost", 1]);
  assert.deepEqual(await run(false, [], dropped), ["lost", 1]);
  // The next try looks first, and sends nothing when it cannot look.
  assert.deepEqual(await run(true, [[column]]), ["added", 0]);
  assert.deepEqual(await run(true, []), ["lost", 0]);
  assert.deepEqual(await run(true, [[]]), ["added", 1]);
  // The first try finished between the look and the second try.
  assert.deepEqual(await run(true, [[], [column]], no(409)), ["added", 1]);
  assert.deepEqual(await run(true, [[]], no(409)), ["lost", 1]);
  // A clear refusal, also when someone else has the name.
  assert.deepEqual(await run(false, [[]], no(422, "Bad")), ["Bad", 1]);
  for (const other of [
    { ...column, source: "web" },
    { ...column, definition: { ...definition, input_field: "Other" } },
    { ...column, definition: { ...definition, prompt: "Something else?" } },
    { name, source },
  ])
    assert.deepEqual(await run(false, [[other]], no(409)), ["No", 1]);
});

test("a rule counts as added only with the same formula", async () => {
  const body = canEmail("can_email", "email_check");
  const add = (formula) =>
    addOnce({
      body,
      list: async () => [{ name: "can_email", definition: { formula } }],
      send: async () => {
        throw Object.assign(new Error("Taken"), { status: 409 });
      },
    });
  await add(body.formula);
  await assert.rejects(add('other != "invalid"'), /Taken/);
});

test("a job title becomes one question and one name", () => {
  assert.equal(
    siteField(table(["Name", "Company Website"])),
    "Company Website",
  );
  assert.equal(siteField(table(["Name", "City"])), "Name");
  assert.match(titleProblem("   "), /Write a job title/);
  assert.match(titleProblem("a".repeat(121)), /too long/);
  assert.equal(titleProblem(` ${"a".repeat(120)} `), undefined);
  assert.match(titleProblem("Head of {{domain}}"), /Remove \{\{/);
  assert.equal(titleName("Head of Sales", table()), "head_of_sales");
  const used = table(["head_of_sales"]);
  assert.equal(titleName("Head of Sales", used), "head_of_sales_2");
  assert.equal(titleName("販売部長", table()), "");
  // Words typed in capitals stay, so the heading reads as it was typed.
  for (const [title, name] of [
    ["CEO", "CEO"],
    [" VP of  Sales", "VP_of_sales"],
    ["Head of B2B Sales", "head_of_B2B_sales"],
    ["CEO / Co-Founder", "CEO_co_founder"],
    ["Ceo", "ceo"],
    ["Head of R&D", "head_of_r_d"],
    ["Chief of Staff", "chief_of_staff"],
  ])
    assert.equal(titleName(title, table()), name, title);
  assert.equal(titleName("CEO", table(["ceo"])), "CEO_2");
  assert.equal(heading(titleName("CEO", table())), "CEO");
  assert.equal(heading(titleName("VP of Sales", table())), "VP of sales");
  const sent = personColumn({
    title: " Head  of Sales ",
    name: "head_of_sales",
    input_field: "domain",
    checker: true,
  });
  assert.deepEqual(sent, {
    name: "head_of_sales",
    source: "web",
    input_field: "domain",
    prompt:
      "Who is the Head of Sales at this company now? Give only the person's full name.",
    value_type: "string",
    checker: true,
  });
});

const asked = {
  title: " Head  of Sales ",
  name: "head_of_sales",
  input_field: "domain",
  from: "both",
  limit: "2",
  verify_emails: true,
  mobile_numbers: false,
};

test("asking Hunter and Apollo for people becomes one request", () => {
  const body = contactColumn(asked);
  assert.deepEqual(body, {
    name: "head_of_sales",
    input_field: "domain",
    role: "Head of Sales",
    limit: 2,
    providers: ["hunter", "apollo"],
    verify_emails: true,
    mobile_numbers: false,
  });
  assert.deepEqual(contactColumn({ ...asked, from: "apollo" }).providers, [
    "apollo",
  ]);
  // The server leaves out an option that is off.
  const { mobile_numbers, ...definition } = body;
  const saved = { name: body.name, source: "contacts", definition };
  assert.equal(isSame(saved, body), true);
  assert.equal(isSame({ ...saved, source: "web" }, body), false);
  for (const other of [
    { role: "CEO" },
    { limit: 1 },
    { providers: ["hunter"] },
    { mobile_numbers: true },
  ])
    assert.equal(isSame(saved, { ...body, ...other }), false);
});

test("it looks first where a key works", () => {
  const first = (...keys) => firstPlace({ keys });
  assert.equal(firstPlace({ keys: null }), "web");
  assert.equal(first(), "web");
  assert.equal(first(key("serper")), "web");
  assert.equal(first(key("hunter")), "hunter");
  assert.equal(first(key("apollo")), "apollo");
  assert.equal(first(key("apollo"), key("hunter")), "both");
  // The price for facts about a company is another one.
  assert.equal(first(key("hunter", "hunter")), "hunter");
  assert.equal(first(key("hunter", "hunter.contacts")), "web");
});

test("what asking Hunter or Apollo may still need", () => {
  const warn = (keys, form, rest) =>
    contactWarnings(
      { keys, test_mode: false, manage: true, ...rest },
      { ...asked, verify_emails: false, ...form },
    );
  const both = [key("hunter"), key("apollo")];
  assert.deepEqual(warn(both), []);
  assert.deepEqual(warn([], {}, { test_mode: true }), []);
  assert.deepEqual(warn(null), []);
  const none = warn([]);
  assert.equal(none.length, 2);
  assert.match(none[0], /no Hunter key yet\. Add one on the Keys page/);
  assert.match(none[1], /no Apollo key yet/);
  assert.equal(warn([], { from: "hunter" }).length, 1);
  assert.match(
    warn([key("hunter", "hunter.contacts")], { from: "hunter" })[0],
    /no price for Hunter/,
  );
  // Only what was ticked needs a key.
  assert.match(warn(both, { verify_emails: true }).join(), /no Reoon key/);
  assert.match(
    warn(both, { mobile_numbers: true }).join(),
    /no FullEnrich key/,
  );
});

test("only lists that a people search made are people", () => {
  assert.equal(isPeople([jane]), true);
  assert.equal(isPeople([{ name: "", source: "apollo" }]), true);
  for (const other of [
    [],
    null,
    undefined,
    "Ann Lee",
    ["Ann Lee"],
    [jane, "Ann Lee"],
    [jane, null],
    [{ name: "Ann Lee" }],
    [{ ...jane, name: 7 }],
    [{ ...jane, source: "other" }],
    [{ ...jane, source: "toString" }],
    // Any list can be saved, so none of these may break the page.
    [{ ...jane, source: { toString: 1 } }],
    [{ ...jane, source: ["hunter"] }],
    [{ ...jane, source: 1 }],
    [[jane]],
    { 0: jane, length: 1 },
  ])
    assert.equal(isPeople(other), false, JSON.stringify(other));
});

test("people read as one line", () => {
  assert.equal(peopleText([jane]), "Jane Doe, Head of Sales");
  assert.equal(
    peopleText([jane, jane, jane]),
    "Jane Doe, Head of Sales and 2 more",
  );
  assert.equal(
    peopleText([{ ...jane, title: null }, jane]),
    "Jane Doe and 1 more",
  );
  assert.equal(peopleText([{ ...jane, name: " " }]), "No name, Head of Sales");
  assert.equal(
    peopleText([{ ...jane, title: "Head\nof  Sales" }]),
    "Jane Doe, Head of Sales",
  );
});

test("the panel shows each part that is there", () => {
  assert.deepEqual(
    personDetails({ ...jane, email_status: "risky", mobile: "+1 555" }),
    {
      name: "Jane Doe",
      title: "Head of Sales",
      email: "jane@acme.com",
      link: "mailto:jane@acme.com",
      status: "This address may work",
      mobile: "+1 555",
      source: "From Hunter",
    },
  );
  const bare = personDetails({ name: "Ann", source: "apollo", mobile: null });
  assert.deepEqual(
    [bare.title, bare.email, bare.link, bare.status, bare.mobile, bare.source],
    ["", "", undefined, "", "", "From Apollo"],
  );
});

test("only one plain address becomes a link", () => {
  assert.equal(mailLink("a.b+c@mail.acme.co"), "mailto:a.b+c@mail.acme.co");
  for (const bad of [
    "a@b.co?bcc=x@y.z",
    "a@b.co,x@y.z",
    "a@b.co;x@y.z",
    "a@b.co&cc=x@y.z",
    "a%3Fbcc=x@y.z",
    "a@b.co x@y.z",
    "a@b.co\nbcc:x@y.z",
    "<b>a@b.co</b>",
    "javascript:alert(1)",
    "a@b",
    "@b.co",
    "",
    null,
    ["a@b.co"],
  ])
    assert.equal(mailLink(bad), undefined, String(bad));
});
