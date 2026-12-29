import assert from "node:assert/strict";
import test from "node:test";
import { PROVIDERS } from "../app/lib/providers.js";
import {
  failuresText,
  lastTryText,
  reasonClause,
  reasonText,
} from "../app/lib/reasons.js";

const UNKNOWN = "Something went wrong with this answer.";

test("each cause says what happened and what to do next", () => {
  for (const [code, clause, words] of [
    [
      "no_key:openai",
      "no OpenAI key is saved",
      "No OpenAI key is saved. Add it under Keys.",
    ],
    [
      "key_refused:openai",
      "OpenAI did not accept the key",
      "OpenAI did not accept the key. Check it under Keys.",
    ],
    [
      "refused:firecrawl",
      "Firecrawl refused the request",
      "Firecrawl refused the request. Check the key under Keys, and your account with Firecrawl.",
    ],
    [
      "no_credit:anthropic",
      "Anthropic reported no credit left or a spending limit",
      "Anthropic reported no credit left or a spending limit. Check your account there, then run this again.",
    ],
    [
      "too_many:serper",
      "Serper reported too many requests",
      "Serper reported too many requests. Wait a little, then run this again.",
    ],
    [
      "limit:youcom",
      "You.com reported no credit left or too many requests",
      "You.com reported no credit left or too many requests. Its reply does not say which. Check your credit there, or wait a little and run this again.",
    ],
    [
      "no_price:pdl",
      "a price is missing for People Data Labs",
      "A price is missing for People Data Labs. The person who runs the server has to set it in OPENCLAY_PRICES.",
    ],
    [
      "no_answer:zenrows",
      "no usable answer came from ZenRows",
      "No usable answer came from ZenRows. Running this again can help.",
    ],
    [
      "page",
      "none of the pages found could be read",
      "None of the pages found could be read.",
    ],
    ["other", "something went wrong", UNKNOWN],
    ["Could not process this value", "something went wrong", UNKNOWN],
    [
      "conflicting segment rules",
      "a row's tags fit two different segment rules",
      "This row's tags fit two different segment rules. Keep only one of those tags on the row, then run this again.",
    ],
  ])
    assert.deepEqual([reasonClause(code), reasonText(code)], [clause, words]);
});

test("a missing web search key names both services", () => {
  assert.equal(reasonClause("no_key:search"), "no web search key is saved");
  assert.equal(
    reasonText("no_key:search"),
    "No web search key is saved. Add Serper or You.com under Keys.",
  );
});

test("a column's own web service never points to the Keys page", () => {
  assert.equal(
    reasonText("no_key:http"),
    "No key is saved for the column's web service. Add it under “Columns” on the Grid, with “Edit” next to this column. Only a workspace owner can open it.",
  );
  assert.equal(
    reasonText("refused:http"),
    "The column's web service refused the request. Check the key and the request under “Columns” on the Grid, with “Edit” next to this column. Only a workspace owner can open it.",
  );
  for (const cause of ["key_refused", "no_credit", "too_many", "no_answer"]) {
    assert.match(reasonText(cause + ":http"), /the column's web service/i);
    assert.doesNotMatch(reasonText(cause + ":http"), /\bKeys\b/);
  }
});

test("a service that the Keys page does not offer is not looked for there", () => {
  for (const [id, name] of [
    ["apollo", "Apollo"],
    ["hunter", "Hunter"],
  ])
    assert.equal(
      reasonText("no_key:" + id),
      `No ${name} key is saved. The Keys page does not offer ${name}, so a workspace owner has to add the key through the API.`,
    );
});

test("every service on the Keys page has words for every cause", () => {
  const causes =
    "no_key key_refused refused no_credit too_many limit no_price no_answer";
  for (const [id, name] of Object.values(PROVIDERS).flatMap(Object.entries))
    for (const cause of causes.split(" "))
      assert.ok(reasonText(`${cause}:${id}`).includes(name), cause + id);
});

test("an unknown code never shows, whatever it holds", () => {
  for (const code of [
    "new_cause:openai",
    "no_key:newservice",
    "no_key",
    "no_key:",
    "no_key:openai:more",
    "page:openai",
    "constructor",
    "no_key:constructor",
    "toString:openai",
    "",
    null,
    undefined,
    7,
  ]) {
    assert.equal(reasonText(code), UNKNOWN);
    assert.equal(reasonClause(code), "something went wrong");
  }
});

test("one reason for every failure needs no count of its own", () => {
  assert.equal(
    failuresText({ "no_key:openai": 3 }, 3),
    "no OpenAI key is saved",
  );
});

test("a count shows when some failures have no reason", () => {
  assert.equal(
    failuresText({ "no_key:openai": 2 }, 3),
    "no OpenAI key is saved (2)",
  );
});

test("several reasons come most common first, and ties keep one order", () => {
  const said =
    "no OpenAI key is saved (1,200), Serper reported too many requests (2), something went wrong (2)";
  const pairs = [
    ["too_many:serper", 2],
    ["other", 2],
    ["no_key:openai", 1200],
  ];
  assert.equal(failuresText(Object.fromEntries(pairs), 1204), said);
  // The server does not promise an order, and the line is read again and again.
  assert.equal(failuresText(Object.fromEntries(pairs.reverse()), 1204), said);
});

test("after three reasons the rest are counted together", () => {
  assert.equal(
    failuresText(
      {
        "no_answer:pdl": 1,
        "no_key:openai": 5,
        "no_price:serper": 3,
        "too_many:serper": 4,
        "limit:reoon": 2,
      },
      15,
    ),
    "no OpenAI key is saved (5), Serper reported too many requests (4), a price is missing for Serper (3), something else (3)",
  );
});

test("codes that read the same are counted as one", () => {
  assert.equal(
    failuresText(
      { other: 1, "Could not process this value": 1, "new:thing": 1 },
      3,
    ),
    "something went wrong",
  );
});

test("no reasons say nothing", () => {
  for (const none of [undefined, null, {}, { other: 0 }])
    assert.equal(failuresText(none, 3), "");
});

const last = (status, reason = null) => ({ run_id: 5, status, reason });

test("the reason stands where the answer is missing", () => {
  assert.equal(
    lastTryText(last("failed", "no_key:openai"), false),
    "No OpenAI key is saved. Add it under Keys.",
  );
  assert.equal(
    lastTryText(last("unsupported", "page"), false),
    "None of the pages found could be read.",
  );
  assert.equal(lastTryText(last("failed", "other"), false), UNKNOWN);
});

test("next to a kept answer it says that only the last try failed", () => {
  assert.equal(
    lastTryText(last("failed", "no_key:openai"), true),
    "The last try failed: no OpenAI key is saved. Add it under Keys.",
  );
  assert.equal(
    lastTryText(last("failed", "conflicting segment rules"), true),
    "The last try failed: this row's tags fit two different segment rules. Keep only one of those tags on the row, then run this again.",
  );
  assert.equal(
    lastTryText(last("unsupported", "page"), true),
    "The last try found no answer: none of the pages found could be read.",
  );
  // “This answer” would blame the one that is shown.
  assert.equal(
    lastTryText(last("failed", "other"), true),
    "The last try failed: something went wrong.",
  );
});

test("without a reason, or after a good try, nothing is added", () => {
  for (const answered of [true, false])
    for (const nothing of [
      null,
      undefined,
      last("failed"),
      last("unsupported"),
      last("done", "other"),
      last("skipped", "other"),
    ])
      assert.equal(lastTryText(nothing, answered), "");
});

test("the next step fits the service", () => {
  assert.equal(
    reasonText("key_refused:hunter"),
    "Hunter did not accept the key. The Keys page does not offer Hunter, so a workspace owner has to replace the key through the API.",
  );
  assert.equal(
    reasonText("refused:apollo"),
    "Apollo refused the request. Check your account with Apollo, and the key saved for it.",
  );
  assert.equal(
    reasonText("no_price:openai"),
    "A price is missing for OpenAI. Each AI model needs its own price. The person who runs the server has to set it in OPENCLAY_PRICES.",
  );
  assert.equal(
    reasonText("no_answer:openai"),
    "No usable answer came from OpenAI. Running this again can help. If it keeps failing, check the AI model this column uses.",
  );
  assert.equal(
    reasonText("no_answer:http"),
    "No usable answer came from the column's web service. Running this again can help. If it keeps failing, check the request under “Columns” on the Grid, with “Edit” next to this column. Only a workspace owner can open it.",
  );
});
