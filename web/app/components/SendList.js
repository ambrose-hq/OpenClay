import { useState } from "react";
import api from "../lib/api";
import { itemParts, sending, sent } from "../lib/links";
import links from "./Links.module.css";
import styles from "./Tools.module.css";

/** Turn the items of a list column, such as people, into rows of a table. */
export default function SendList({ act, table, tableId, column, open }) {
  const parts = itemParts(table.rows, column.id).filter(
    // What finding a person cost is not a fact about them.
    (p) => column.source !== "contacts" || p !== "cost",
  );
  const [tables, setTables] = useState();
  const [target, setTarget] = useState(null);
  const [form, setForm] = useState(() => ({
    name: "",
    items: Object.fromEntries(
      parts.map((p) => [p, p === "$" ? column.name : p]),
    ),
    parents: Object.fromEntries(table.fields.map((f) => [f, ""])),
    key: parts.includes("email")
      ? "email"
      : parts.length === 1 && parts[0] === "$"
        ? column.name
        : "",
    match: "text",
  }));
  const [report, setReport] = useState();
  const fields = [
    ...new Set(
      [...Object.values(form.items), ...Object.values(form.parents)]
        .map((f) => f.trim())
        .filter(Boolean),
    ),
  ];
  function choose(id) {
    if (!id) {
      setTarget(null);
      return;
    }
    act(async () => {
      const found = await api(`/v1/tables/${id}?limit=1`);
      const same = (name) => (found.fields.includes(name) ? name : "");
      setTarget({ ...found, id });
      setForm((f) => ({
        ...f,
        items: Object.fromEntries(
          parts.map((p) => [p, p === "$" ? found.key_field : same(p)]),
        ),
        parents: Object.fromEntries(table.fields.map((p) => [p, ""])),
      }));
    });
  }
  const pair = (group, from, label) => (
    <label key={group + from}>
      <span>{label}</span>
      {target ? (
        <select
          value={form[group][from]}
          onChange={(e) =>
            setForm({
              ...form,
              [group]: { ...form[group], [from]: e.target.value },
            })
          }
        >
          <option value="">Leave out</option>
          {target.fields.map((f) => (
            <option key={f}>{f}</option>
          ))}
        </select>
      ) : (
        <input
          maxLength={200}
          placeholder="Leave out"
          value={form[group][from]}
          onChange={(e) =>
            setForm({
              ...form,
              [group]: { ...form[group], [from]: e.target.value },
            })
          }
        />
      )}
    </label>
  );
  return (
    <section className={links.part}>
      <h2>Make rows from this list</h2>
      <p>
        Every item in {column.name} becomes a row in another table, so you can
        research each one. It is free, and this table stays as it is.
      </p>
      {!parts.length ? (
        <p>Run this column first. Then you can choose what to copy.</p>
      ) : report ? (
        <div className="notice" role="status">
          <span>{sent(report)}</span>
          <button
            type="button"
            onClick={() => act(() => open(report.table_id))}
          >
            Open the table
          </button>
        </div>
      ) : !tables ? (
        <div className={styles.buttons}>
          <button
            type="button"
            onClick={() => act(async () => setTables(await api("/tables")))}
          >
            Choose what to copy
          </button>
        </div>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            act(async () =>
              setReport(
                await api(
                  `/v1/tables/${tableId}/send`,
                  sending({
                    ...form,
                    columnId: column.id,
                    target: target?.id,
                    key: target ? target.key_field : form.key,
                  }),
                ),
              ),
            );
          }}
        >
          <label>
            Add the rows to
            <select
              value={target?.id ?? ""}
              onChange={(e) => choose(Number(e.target.value))}
            >
              <option value="">A new table</option>
              {tables
                .filter((t) => t.id !== Number(tableId))
                .map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
            </select>
          </label>
          {!target && (
            <label>
              Name of the new table
              <input
                required
                maxLength={200}
                placeholder="People"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </label>
          )}
          <fieldset className={links.pairs}>
            <legend>From each item, and the field it goes to</legend>
            {parts.map((p) => pair("items", p, p === "$" ? "The item" : p))}
          </fieldset>
          <fieldset className={links.pairs}>
            <legend>Also copy from the row it came from</legend>
            {table.fields.map((f) => pair("parents", f, f))}
          </fieldset>
          {target ? (
            <p>Items whose {target.key_field} is already there are skipped.</p>
          ) : (
            <>
              <label>
                Add only one row for each
                <select
                  required
                  value={fields.includes(form.key) ? form.key : ""}
                  onChange={(e) => setForm({ ...form, key: e.target.value })}
                >
                  <option value="" disabled>
                    Choose a field
                  </option>
                  {fields.map((f) => (
                    <option key={f}>{f}</option>
                  ))}
                </select>
              </label>
              <label>
                Compare it as
                <select
                  value={form.match}
                  onChange={(e) => setForm({ ...form, match: e.target.value })}
                >
                  <option value="text">Text</option>
                  <option value="domain">A website</option>
                </select>
              </label>
            </>
          )}
          <button className="primary">Add the rows</button>
        </form>
      )}
    </section>
  );
}
