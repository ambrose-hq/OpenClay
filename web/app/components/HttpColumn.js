import { useEffect, useRef, useState } from "react";
import api from "../lib/api";
import {
  buildRequest,
  insertAt,
  keyName,
  kindOf,
  nameFor,
  requestForm,
  show,
  values,
  website,
} from "../lib/http";
import styles from "./HttpColumn.module.css";

const KEY_PLACES = [
  ["none", "No key"],
  ["bearer", "Authorization: Bearer"],
  ["header", "A header"],
  ["address", "The web address"],
];
const KINDS = [
  ["string", "Text"],
  ["number", "Number"],
  ["bool", "Yes or no"],
  ["date", "Date"],
  ["list", "List"],
];
const FEW = 12;

export default function HttpColumn({
  act,
  table,
  tableId,
  added,
  editing,
  report,
}) {
  const base = `/v1/tables/${tableId}/http`;
  const names = [...table.fields, ...table.columns.map((c) => c.name)].filter(
    (n) => n !== editing?.name,
  );
  const [form, setForm] = useState({
    url: "",
    method: "GET",
    auth: "none",
    authName: "",
    key: "",
    headers: "",
    body: "",
    ...(editing && requestForm(editing.definition)),
  });
  const [keys, setKeys] = useState([]);
  const [rowId, setRowId] = useState(table.rows[0]?.id || "");
  const [reply, setReply] = useState();
  const [find, setFind] = useState("");
  const [choice, setChoice] = useState(
    editing
      ? {
          path: editing.definition.path,
          kind: editing.definition.value_type,
        }
      : { path: null },
  );
  // Kept here, because the field for it goes away with an old reply.
  const [cost, setCost] = useState(
    editing ? String(Number(editing.definition.cost)) : "",
  );
  const cursor = useRef({ field: "url", at: 0 });
  // A reply without the saved value clears the choice, which changes nothing yet.
  const chosen =
    editing && choice.path === null
      ? [editing.definition.path, editing.definition.value_type]
      : [choice.path, choice.kind];
  useEffect(() => report?.([form, ...chosen, cost]), [form, choice, cost]);

  useEffect(() => {
    act(async () => setKeys(await api("/v1/http-keys?limit=500")));
  }, []);

  const host = website(form.url);
  const saved = keys.find((k) => k.name === keyName(host) && k.host === host);

  function set(field, value) {
    setForm((f) => ({ ...f, [field]: value }));
    // An old reply says nothing about the changed request.
    setReply();
  }
  const text = (field) => ({
    value: form[field],
    onChange: (e) => {
      cursor.current = { field, at: e.target.selectionStart };
      set(field, e.target.value);
    },
    onSelect: (e) => {
      cursor.current = { field, at: e.target.selectionStart };
    },
  });

  // Saves a newly typed key first, so the request itself never carries it.
  async function prepare() {
    const request = buildRequest(form);
    if (form.auth !== "none" && form.key) {
      const made = await api(
        "/v1/http-keys/" + keyName(host),
        { host, key: form.key.trim() },
        "PUT",
      );
      setKeys((all) => [...all.filter((k) => k.name !== made.name), made]);
      setForm((f) => ({ ...f, key: "" }));
    }
    return request;
  }

  function attempt(e) {
    e.preventDefault();
    act(async () => {
      const request = await prepare();
      const result = await api(base + "/try", { ...request, row_id: +rowId });
      setReply(result.reply);
      setFind("");
      if (!values(result.reply).some((v) => v.path === choice.path))
        setChoice({ path: null });
    });
  }

  function add(e) {
    e.preventDefault();
    act(async () => {
      const request = await prepare();
      const body = {
        ...request,
        name: editing?.name || choice.name.trim(),
        path: choice.path,
        value_type: choice.kind,
        cost: cost || "0",
      };
      if (editing) await api(`${base}/${editing.id}`, body, "PUT");
      else await api(base, body);
      await added();
    });
  }

  const all = reply === undefined ? [] : values(reply);
  const shown = all.filter((v) =>
    (v.path + " " + show(v.value)).toLowerCase().includes(find.toLowerCase()),
  );
  const picked = all.find((v) => v.path === choice.path);

  return (
    <div className={styles.split}>
      <form className={styles.form} onSubmit={attempt}>
        <h2>{editing ? "What it does" : "Ask another web service"}</h2>
        <p>
          The service is asked once for each row, and one value from its answer
          goes in the column.
        </p>
        <label className={styles.whole}>
          Web address
          <textarea
            required
            rows={2}
            spellCheck={false}
            placeholder="https://api.example.com/companies?domain={{domain}}"
            {...text("url")}
          />
        </label>
        <label>
          Insert a column
          <select
            value=""
            onChange={(e) => {
              const { field, at } = cursor.current;
              set(field, insertAt(form[field], at, e.target.value));
              cursor.current = { field, at: at + e.target.value.length + 4 };
            }}
          >
            <option value="" disabled>
              Choose a column
            </option>
            {names.map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </label>
        <label>
          Method
          <select
            value={form.method}
            onChange={(e) => set("method", e.target.value)}
          >
            <option value="GET">GET, to look something up</option>
            <option value="POST">POST, to send a body</option>
          </select>
        </label>
        {form.method === "POST" && (
          <label className={styles.whole}>
            Body, as JSON
            <textarea
              rows={4}
              spellCheck={false}
              placeholder={'{"website": "{{domain}}"}'}
              {...text("body")}
            />
          </label>
        )}
        <label>
          Send the API key in
          <select
            value={form.auth}
            onChange={(e) => {
              const auth = e.target.value;
              set("auth", auth);
              set(
                "authName",
                { header: "X-Api-Key", address: "api_key" }[auth] || "",
              );
            }}
          >
            {KEY_PLACES.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {["header", "address"].includes(form.auth) && (
          <label>
            {form.auth === "header" ? "Header name" : "Name in the address"}
            <input
              required
              spellCheck={false}
              value={form.authName}
              onChange={(e) => set("authName", e.target.value)}
            />
          </label>
        )}
        {form.auth !== "none" && (
          <label className={styles.whole}>
            API key
            <input
              type="password"
              autoComplete="off"
              required={!saved}
              value={form.key}
              placeholder={
                saved ? `Saved, ending ${saved.masked.slice(4)}` : ""
              }
              onChange={(e) => set("key", e.target.value)}
            />
            <small>
              {saved
                ? "Leave this empty to use the saved key. A new key replaces it everywhere."
                : `Stored encrypted and only ever sent to ${host || "this website"}.`}
            </small>
          </label>
        )}
        <details className={styles.whole}>
          <summary>Other headers</summary>
          <textarea
            aria-label="Other headers, one per line"
            rows={3}
            spellCheck={false}
            placeholder="Accept-Language: en"
            {...text("headers")}
          />
        </details>
        <div className={styles.attempt}>
          <label>
            Try it with
            <select value={rowId} onChange={(e) => setRowId(e.target.value)}>
              {table.rows.slice(0, 100).map((row) => (
                <option key={row.id} value={row.id}>
                  {row.inputs[table.fields[0]] || "Row " + row.id}
                </option>
              ))}
            </select>
          </label>
          <button className="primary" disabled={!rowId}>
            Try it
          </button>
        </div>
      </form>
      {reply !== undefined && (
        <form className={styles.form} onSubmit={add}>
          <h2>{all.length ? "Pick the value to keep" : "Nothing came back"}</h2>
          {all.length ? (
            <>
              {all.length > FEW && (
                <label className={styles.whole}>
                  Find in the answer
                  <input
                    type="search"
                    value={find}
                    onChange={(e) => setFind(e.target.value)}
                  />
                </label>
              )}
              <ul className={styles.values}>
                {shown.map(({ path, value }) => (
                  <li key={path}>
                    <button
                      type="button"
                      aria-pressed={path === choice.path}
                      onClick={() =>
                        setChoice({
                          path,
                          kind: kindOf(value),
                          name: nameFor(path, names),
                        })
                      }
                    >
                      <span>{path || "The whole answer"}</span>
                      <b>{show(value)}</b>
                    </button>
                  </li>
                ))}
                {!shown.length && <li>Nothing matches “{find}”.</li>}
              </ul>
            </>
          ) : (
            <p>
              The service has nothing for this row. Try another row, or check
              the web address.
            </p>
          )}
          {picked && (
            <>
              <p role="status">
                Keeps {picked.path || "the whole answer"}, which is{" "}
                <b>{show(picked.value).slice(0, 200) || "empty"}</b> here.
              </p>
              {!editing && (
                <label>
                  Column name
                  <input
                    required
                    value={choice.name}
                    onChange={(e) =>
                      setChoice({ ...choice, name: e.target.value })
                    }
                  />
                </label>
              )}
              <label>
                Kind of value
                <select
                  value={choice.kind}
                  onChange={(e) =>
                    setChoice({ ...choice, kind: e.target.value })
                  }
                >
                  {KINDS.map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Price per row ($)
                <input
                  type="number"
                  min="0"
                  max="100"
                  step="any"
                  placeholder="0"
                  value={cost}
                  onChange={(e) => setCost(e.target.value)}
                />
                <small>
                  What the service charges you. Counts towards budgets.
                </small>
              </label>
              <button>{editing ? "Save changes" : "Add column"}</button>
            </>
          )}
        </form>
      )}
    </div>
  );
}
