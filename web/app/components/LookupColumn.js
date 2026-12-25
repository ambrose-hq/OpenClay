import { useEffect, useState } from "react";
import api from "../lib/api";
import { lookup } from "../lib/links";
import styles from "./AiColumn.module.css";

/** The names a single value can be read from. */
const single = (fields, columns) => [
  ...fields,
  ...columns.filter((c) => c.value_type !== "list").map((c) => c.name),
];

/** Fill a column with a value from another table, or count what matches there. */
export default function LookupColumn({ act, table, tableId, added }) {
  const [tables, setTables] = useState();
  const [other, setOther] = useState(null);
  const own = single(table.fields, table.columns);
  const [form, setForm] = useState({
    name: "",
    local: table.key_field,
    match: "",
    mode: "first",
    value: "",
  });
  useEffect(() => {
    act(async () => setTables(await api("/tables")));
  }, []);
  const others = tables?.filter((t) => t.id !== Number(tableId)) || [];
  const text = (field) => ({
    value: form[field],
    onChange: (e) => setForm({ ...form, [field]: e.target.value }),
  });
  function choose(id) {
    act(async () => {
      const found = await api(`/v1/tables/${id}?limit=1`);
      setOther({ ...found, id });
      setForm((f) => ({ ...f, match: found.key_field, value: "" }));
    });
  }
  const values = other && [
    ...other.fields,
    ...other.columns.map((c) => c.name),
  ];
  return (
    <form
      className={styles.form}
      onSubmit={(e) => {
        e.preventDefault();
        act(async () => {
          await api(
            `/v1/tables/${tableId}/lookups`,
            lookup({ ...form, source: other.id }),
          );
          await added();
        });
      }}
    >
      <h2>Use another table</h2>
      <p>
        It finds the row in the other table that matches, and keeps the proof
        behind the value. It is free to run. If the value changes there, the
        answer here is marked out of date.
      </p>
      {tables && !others.length ? (
        <p>This is your only table. Start another list first.</p>
      ) : (
        <label>
          Table to look in
          <select
            required
            value={other?.id ?? ""}
            onChange={(e) => choose(Number(e.target.value))}
          >
            <option value="" disabled>
              Choose a table
            </option>
            {others.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {other && (
        <>
          <fieldset>
            <legend>What do you want from it?</legend>
            {[
              ["first", "A value from the first match"],
              ["count", "How many rows match"],
            ].map(([mode, label]) => (
              <label key={mode}>
                <input
                  type="radio"
                  name="mode"
                  checked={form.mode === mode}
                  onChange={() => setForm({ ...form, mode })}
                />
                {label}
              </label>
            ))}
          </fieldset>
          <label>
            Rows match when this table’s
            <select {...text("local")}>
              {own.map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
          <label>
            is the same as its
            <select {...text("match")}>
              {single(other.fields, other.columns).map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
          {form.mode === "first" && (
            <label>
              Value to copy
              <select required {...text("value")}>
                <option value="" disabled>
                  Choose a column
                </option>
                {values.map((n) => (
                  <option key={n}>{n}</option>
                ))}
              </select>
            </label>
          )}
          <label>
            Column name
            <input
              required
              maxLength={63}
              placeholder="Employer size"
              {...text("name")}
            />
          </label>
          <button>Add column</button>
        </>
      )}
    </form>
  );
}
