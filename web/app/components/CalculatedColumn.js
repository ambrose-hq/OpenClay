import { useEffect, useRef, useState } from "react";
import api from "../lib/api";
import { buildCalculation, EXAMPLES, named, RESULTS } from "../lib/calculate";
import { insertAt } from "../lib/http";
import styles from "./AiColumn.module.css";
import TriedAnswers from "./TriedAnswers";

/** Work out a column from the others: a score, a band, joined text. */
export default function CalculatedColumn({
  act,
  table,
  tableId,
  added,
  editing,
  report,
}) {
  const base = `/v1/tables/${tableId}/calculated`;
  const names = [...table.fields, ...table.columns.map((c) => c.name)].filter(
    (n) => n !== editing?.name,
  );
  const rows = table.rows.slice(0, 3).map((r) => r.id);
  const [form, setForm] = useState({
    request: "",
    formula: editing?.definition.formula || "",
    value_type: editing?.definition.value_type || "number",
    name: "",
  });
  const [tried, setTried] = useState();
  const [wrote, setWrote] = useState("");
  const cursor = useRef(0);
  useEffect(() => report?.(form), [form]);

  function set(field, value) {
    setForm((f) => ({ ...f, [field]: value }));
    if (field === "formula" || field === "value_type") setTried();
  }
  const text = (field) => ({
    value: form[field],
    onChange: (e) => set(field, e.target.value),
  });
  const attempt = async (body) =>
    setTried((await api(base + "/try", { ...body, row_ids: rows })).answers);

  function suggest() {
    act(async () => {
      const { formula, value_type, cost, test_mode } = await api(
        base + "/suggest",
        { request: form.request, row_ids: rows },
      );
      setForm((f) => ({ ...f, formula, value_type }));
      cursor.current = formula.length;
      setWrote(
        test_mode
          ? "Test mode is on, so this is a sample formula."
          : `Written for $${Number(cost).toFixed(4)}. Check it, then add the column. Running it is free.`,
      );
      if (rows.length) await attempt({ formula, value_type });
    });
  }

  function add(e) {
    e.preventDefault();
    act(async () => {
      const body = named(
        buildCalculation(form, names),
        // The column can have got another name since this form opened.
        editing?.name || form.name,
      );
      if (editing) await api(`${base}/${editing.id}`, body, "PUT");
      else await api(base, body);
      await added();
    });
  }

  return (
    <div className={styles.split}>
      <form className={styles.form} onSubmit={add}>
        <h2>{editing ? "What it does" : "Calculate a column"}</h2>
        <p>
          For scores, size bands and joined text. It is free to run, and the
          same facts always give the same answer.
        </p>
        <label className={styles.whole}>
          Describe it, and AI writes the formula
          <textarea
            rows={2}
            maxLength={2000}
            placeholder="40 points above 100 staff, and 30 more if they are in the US"
            {...text("request")}
          />
        </label>
        <div className={styles.actions}>
          <button
            type="button"
            disabled={form.request.trim().length < 3}
            onClick={suggest}
          >
            Write the formula
          </button>
        </div>
        <label className={styles.whole}>
          Formula
          <textarea
            required
            rows={4}
            maxLength={2000}
            spellCheck={false}
            placeholder={`IF({{${names[0]}}} == "example", 10, 0)`}
            {...text("formula")}
            onSelect={(e) => {
              cursor.current = e.target.selectionStart;
            }}
          />
        </label>
        {wrote && <p role="status">{wrote}</p>}
        <label>
          Insert a column
          <select
            value=""
            onChange={(e) => {
              const name = e.target.value;
              set("formula", insertAt(form.formula, cursor.current, name));
              cursor.current += name.length + 4;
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
          The answer is
          <select {...text("value_type")}>
            {RESULTS.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <details className={styles.whole}>
          <summary>What a formula can do</summary>
          <dl className={styles.examples}>
            {EXAMPLES.map(([what, formula]) => (
              <div key={what}>
                <dt>{what}</dt>
                <dd>
                  <code>{formula}</code>
                </dd>
              </div>
            ))}
          </dl>
        </details>
        {!editing && (
          <label className={styles.whole}>
            Column name
            <input
              required
              maxLength={63}
              placeholder="Lead score"
              {...text("name")}
            />
          </label>
        )}
        <div className={styles.actions}>
          <button
            type="button"
            className={tried ? undefined : "primary"}
            disabled={!form.formula.trim() || !rows.length}
            onClick={() => act(() => attempt(buildCalculation(form, names)))}
          >
            Try it on {rows.length || "a"} {rows.length === 1 ? "row" : "rows"}
          </button>
          <button className={tried ? "primary" : undefined}>
            {editing ? "Save changes" : "Add column"}
          </button>
        </div>
      </form>
      {tried && (
        <TriedAnswers
          heading="What it gives"
          table={table}
          answers={tried}
          blank="Left blank, because a value is missing or does not fit the formula."
          note="Nothing is saved yet."
        />
      )}
    </div>
  );
}
