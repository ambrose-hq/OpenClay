const MOST = 200;

/** People often leave out https:// when they copy an address. */
const full = (url) =>
  !url.trim() || url.includes("://") ? url.trim() : "https://" + url.trim();

export function website(url) {
  try {
    return new URL(full(url)).hostname;
  } catch {
    return "";
  }
}

/** One saved key per website, named after it. Two websites never share a name. */
export function keyName(host) {
  const name = "key_" + host.replace(/-/g, "__").replace(/[^a-z0-9_]/g, "_");
  if (name.length <= 63) return name;
  let sum = 0;
  for (const letter of host) sum = (sum * 31 + letter.charCodeAt(0)) % 2 ** 40;
  return name.slice(0, 50) + "_" + sum.toString(36);
}

/** Read "Name: value" lines. A line without a colon is reported, not ignored. */
export function readHeaders(text) {
  const headers = {};
  for (const line of text.split("\n").filter((l) => l.trim())) {
    const at = line.indexOf(":");
    if (at < 1)
      throw new Error(`Write each header as Name: value. Check “${line}”.`);
    headers[line.slice(0, at).trim()] = line.slice(at + 1).trim();
  }
  return headers;
}

/** Turn what the form holds into the request the server expects. */
export function buildRequest(form) {
  let url = full(form.url);
  const headers = readHeaders(form.headers);
  const key = `{{secret.${keyName(website(url))}}}`;
  if (form.auth === "bearer") headers.Authorization = "Bearer " + key;
  if (form.auth === "header") headers[form.authName.trim()] = key;
  if (form.auth === "address") {
    const [address, hash] = url.split("#");
    url =
      address +
      (address.includes("?") ? "&" : "?") +
      encodeURIComponent(form.authName.trim()) +
      "=" +
      key +
      (hash ? "#" + hash : "");
  }
  const request = { url, method: form.method, headers };
  if (form.method === "POST" && form.body.trim()) {
    try {
      request.body = JSON.parse(form.body);
    } catch {
      throw new Error(
        'The body is not valid JSON. Put columns in quotes, like {"site": "{{domain}}"}.',
      );
    }
    if (request.body === null || typeof request.body !== "object")
      throw new Error("The body must be a JSON object or list.");
  }
  return request;
}

/** What the form shows for a saved request. The reverse of buildRequest. */
export function requestForm({ url, method = "GET", headers = {}, body }) {
  const form = { method, auth: "none", authName: "", key: "" };
  const key = `{{secret.${keyName(website(url))}}}`;
  const others = [];
  for (const [name, value] of Object.entries(headers))
    if (form.auth === "none" && value === "Bearer " + key)
      Object.assign(form, { auth: "bearer" });
    else if (form.auth === "none" && value === key)
      Object.assign(form, { auth: "header", authName: name });
    else others.push(`${name}: ${value}`);
  const [address, hash] = url.split("#");
  const [path, query = ""] = address.split(/\?(.*)/s);
  const parts = query.split("&");
  const at = parts.findIndex((part) => part.endsWith("=" + key));
  form.url = url;
  if (form.auth === "none" && at >= 0) {
    form.auth = "address";
    form.authName = decodeURIComponent(
      parts[at].slice(0, -key.length - 1).replace(/\+/g, " "),
    );
    parts.splice(at, 1);
    form.url =
      path +
      (parts.length ? "?" + parts.join("&") : "") +
      (hash ? "#" + hash : "");
  }
  form.headers = others.join("\n");
  form.body = body == null ? "" : JSON.stringify(body, null, 2);
  return form;
}

/** Put a column's placeholder where the cursor was. */
export const insertAt = (text, at, name) =>
  text.slice(0, at) + `{{${name}}}` + text.slice(at);

/**
 * List the values in a reply with the path to each. A list shows itself and what is
 * inside its first item, because the items usually look alike.
 */
export function values(reply) {
  const found = [];
  function walk(item, path) {
    if (found.length >= MOST) return;
    if (Array.isArray(item)) {
      if (path) found.push({ path, value: item });
      if (item.length) walk(item[0], path + "[0]");
    } else if (item && typeof item === "object") {
      for (const [name, value] of Object.entries(item))
        // The server cannot follow these names.
        if (name && !/[.[\]]/.test(name))
          walk(value, path ? path + "." + name : name);
    } else if (item !== null) found.push({ path, value: item });
  }
  walk(reply, "");
  return found;
}

export function show(value) {
  if (Array.isArray(value))
    return value.length === 1 ? "List of 1" : `List of ${value.length}`;
  return String(value);
}

export function kindOf(value) {
  if (Array.isArray(value)) return "list";
  if (typeof value === "number") return "number";
  if (typeof value === "boolean") return "bool";
  if (/^\d{4}-\d{2}-\d{2}(T|$)/.test(value)) return "date";
  // A long run of digits, or one that starts with 0 or +, is an id or a phone number.
  return /^-?(0|[1-9]\d{0,2}(,\d{3})+|[1-9]\d{0,11})(\.\d+)?$/.test(value)
    ? "number"
    : "string";
}

/** Suggest a column name from the last named part of the path. */
export function nameFor(path, taken) {
  const parts = path.split(/[.[\]]+/).filter((p) => p && !/^\d+$/.test(p));
  const base =
    (parts.pop() || "answer")
      .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^[^a-z]+|_+$/g, "")
      .slice(0, 50) || "answer";
  let name = base;
  for (let n = 2; taken.includes(name); n++) name = `${base}_${n}`;
  return name;
}
