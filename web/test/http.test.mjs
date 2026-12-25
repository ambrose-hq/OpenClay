import assert from "node:assert/strict";
import test from "node:test";
import {
  buildRequest,
  insertAt,
  keyName,
  kindOf,
  nameFor,
  readHeaders,
  show,
  values,
  website,
} from "../app/lib/http.js";

const form = {
  url: "https://api.acme.com/c?domain={{domain}}",
  method: "GET",
  auth: "none",
  authName: "",
  key: "typed-key",
  headers: "",
  body: "",
};

test("the website is read from an address with columns in it", () => {
  assert.equal(website(form.url), "api.acme.com");
  assert.equal(website(" api.acme.com/{{site}}"), "api.acme.com");
  assert.equal(website("https://"), "");
  assert.equal(website(""), "");
});

test("two websites never share the name of a saved key", () => {
  const long = "a".repeat(60);
  const hosts = [
    "api.acme-x.com",
    "api-acme.x.com",
    "api.acme.x.com",
    "api--acme.x.com",
    long + ".example.com",
    long + ".example.org",
  ];
  const names = hosts.map(keyName);
  for (const name of names) assert.match(name, /^[a-z][a-z0-9_]{0,62}$/);
  assert.equal(new Set(names).size, hosts.length);
});

test("the key is named in the request and never written in it", () => {
  const place = "{{secret.key_api_acme_com}}";
  for (const auth of ["none", "bearer", "header", "address"]) {
    const made = buildRequest({ ...form, auth, authName: "X-Key" });
    assert.ok(!JSON.stringify(made).includes("typed-key"));
    assert.equal(JSON.stringify(made).includes(place), auth !== "none");
  }
  assert.equal(
    buildRequest({ ...form, auth: "bearer" }).headers.Authorization,
    "Bearer " + place,
  );
  const inAddress = { ...form, auth: "address", authName: "api_key" };
  assert.equal(buildRequest(inAddress).url, `${form.url}&api_key=${place}`);
  assert.equal(
    buildRequest({ ...inAddress, url: "api.acme.com/{{domain}}" }).url,
    `https://api.acme.com/{{domain}}?api_key=${place}`,
  );
});

test("headers and bodies are checked before sending", () => {
  assert.deepEqual(readHeaders("A: 1\n\n B :x: y "), { A: "1", B: "x: y" });
  assert.throws(() => readHeaders("nonsense"), /Name: value/);
  const post = { ...form, method: "POST" };
  assert.deepEqual(buildRequest({ ...post, body: '{"a":"{{x}}"}' }).body, {
    a: "{{x}}",
  });
  assert.equal("body" in buildRequest(post), false);
  assert.equal("body" in buildRequest({ ...form, body: "{" }), false);
  for (const body of ['{"a": {{x}}}', "null", "5"])
    assert.throws(() => buildRequest({ ...post, body }), /JSON/);
});

test("a column goes in where the cursor was", () => {
  assert.equal(insertAt("a/b", 2, "site"), "a/{{site}}b");
});

test("a reply becomes a list of values to pick from", () => {
  const reply = {
    name: "Acme",
    size: 0,
    open: false,
    gone: null,
    "a.b": 1,
    offices: [{ city: "Pune" }, { city: "Delhi" }],
    tags: [],
  };
  assert.deepEqual(
    values(reply).map((v) => [v.path, show(v.value)]),
    [
      ["name", "Acme"],
      ["size", "0"],
      ["open", "false"],
      ["offices", "List of 2"],
      ["offices[0].city", "Pune"],
      ["tags", "List of 0"],
    ],
  );
  assert.deepEqual(values([{ id: 1 }]), [{ path: "[0].id", value: 1 }]);
  assert.deepEqual(values(null), []);
  assert.deepEqual(values("hi"), [{ path: "", value: "hi" }]);
  const wide = Object.fromEntries([...Array(900)].map((_, i) => ["k" + i, i]));
  assert.equal(values(wide).length, 200);
});

test("the kind and the name are suggested", () => {
  const kinds = {
    number: [3, "430", "1,430", "4.5", "0"],
    string: ["Acme", "0123", "+91 98", "12345678901234", "1,43", ""],
    bool: [true],
    date: ["2026-01-05", "2026-01-05T10:00:00Z"],
    list: [[1]],
  };
  for (const [kind, all] of Object.entries(kinds))
    for (const value of all) assert.equal(kindOf(value), kind, String(value));
  assert.equal(nameFor("company.offices[0].staffCount", []), "staff_count");
  assert.equal(nameFor("a.name", ["name", "name_2"]), "name_3");
  assert.equal(nameFor("", []), "answer");
  assert.equal(nameFor("公司[0]", []), "answer");
});
