import assert from "node:assert/strict";
import test from "node:test";

import { KEY_HELP, PROVIDERS, providerName } from "../app/lib/providers.js";

test("each service is offered once and shown by its name", () => {
  const ids = Object.values(PROVIDERS).flatMap((group) => Object.keys(group));
  assert.equal(new Set(ids).size, ids.length);
  assert.equal(providerName("youcom"), "You.com");
  assert.equal(providerName("pdl"), "People Data Labs");
});

test("a key for a service that is not offered still shows", () => {
  assert.equal(providerName("custom"), "custom");
});

// The services' own sites. People type a password there, so a typo would matter.
const HOSTS = {
  openai: "platform.openai.com",
  anthropic: "platform.claude.com",
  adaption: "adaptionlabs.ai",
  serper: "serper.dev",
  youcom: "you.com",
  firecrawl: "www.firecrawl.dev",
  zenrows: "app.zenrows.com",
  pdl: "dashboard.peopledatalabs.com",
  hunter: "hunter.io",
  apollo: "developer.apollo.io",
  reoon: "emailverifier.reoon.com",
  fullenrich: "app.fullenrich.com",
};

test("each service says what it does here and where its key is made", () => {
  const ids = Object.values(PROVIDERS).flatMap((group) => Object.keys(group));
  assert.deepEqual(Object.keys(KEY_HELP).sort(), ids.sort());
  for (const [id, { does, note = "", link }] of Object.entries(KEY_HELP)) {
    assert.match(does, /^[A-Z].+\.$/, id);
    assert.equal(new URL(link).origin, "https://" + HOSTS[id], id);
    // Prices and free offers change, so the page never names them.
    assert.doesNotMatch(does + note, /\bfree\b|[$€£%]|\d/i, id);
  }
});
