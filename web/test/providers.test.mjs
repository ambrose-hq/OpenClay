import assert from "node:assert/strict";
import test from "node:test";

import { PROVIDERS, providerName } from "../app/lib/providers.js";

test("each service is offered once and shown by its name", () => {
  const ids = Object.values(PROVIDERS).flatMap((group) => Object.keys(group));
  assert.equal(new Set(ids).size, ids.length);
  assert.equal(providerName("youcom"), "You.com");
  assert.equal(providerName("pdl"), "People Data Labs");
});

test("a key for a service that is not offered still shows", () => {
  assert.equal(providerName("custom"), "custom");
});
