import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const app = fileURLToPath(new URL("../app", import.meta.url));
const read = (name) => readFileSync(join(app, name), "utf8");
const files = readdirSync(app, { recursive: true });
const [, shared, rules] = read("style.css").match(
  /(\n:root \{[\s\S]*?\n\})([\s\S]*)/,
);
const sheets = files
  .filter((name) => name.endsWith(".css"))
  .map((name) => [name, name === "style.css" ? rules : read(name)]);

/** Lists each declaration whose value breaks the rule, without its var()s. */
function broken(property, rule) {
  return sheets.flatMap(([name, css]) =>
    [
      ...css
        .replace(/\/\*[\s\S]*?\*\//g, "")
        .matchAll(/([\w-]+):([^;{}]+)[;}]/g),
    ]
      .filter(([, key]) => property.test(key))
      .filter(([, , value]) => rule.test(value.replace(/var\(--[\w-]+\)/g, "")))
      .map(([line]) => `${name}: ${line}`),
  );
}

test("colours are set once, in the :root block of style.css", () => {
  const colour =
    /#[0-9a-f]{3,8}\b|\b(rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|color-mix)\(|\b(white|black|red|green|blue|yellow|orange|pink|purple|brown|gold|teal|navy|silver|gr[ae]y)\b/i;
  assert.deepEqual(broken(/./, colour), []);
});

test("type and corner radius come from the shared values", () => {
  // `/ 1.4` is a line height. It belongs to the text, not to the shared values.
  assert.deepEqual(
    broken(
      /^font(-size|-family|-weight)?$|radius$/,
      /^(?!\s*(\/ [\d.]+|0|inherit|\s)*$)/,
    ),
    [],
  );
});

test("spacing comes from the shared values", () => {
  assert.deepEqual(broken(/^(padding|margin|gap|\w+-gap)/, /\d(rem|px)\b/), []);
});

test("every shared value that is used exists", () => {
  const known = new Set(shared.match(/--[\w-]+(?=:)/g));
  for (const name of files.filter((name) => /\.(css|js)$/.test(name)))
    for (const [, used] of read(name).matchAll(/var\(\s*(--[\w-]+)/g))
      assert.ok(known.has(used), `${name} uses ${used}`);
});
