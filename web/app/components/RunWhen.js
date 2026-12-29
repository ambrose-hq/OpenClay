import { useEffect, useState } from "react";
import api from "../lib/api";
import { CHECKS, condition, readCondition } from "../lib/links";
import links from "./Links.module.css";
import styles from "./Tools.module.css";

/** Run a column only on the rows that need it. */
export default function RunWhen({ act, table, path, column, saved, report }) {
  const { run_if } = column;
  const shown = run_if ? readCondition(run_if) : undefined;
  const [mode, setMode] = useState(
    !run_if ? "all" : shown ? "simple" : "formula",
  );
  const [form, setForm] = useState(
    shown || { field: "", check: "filled", value: "" },
  );
  const [formula, setFormula] = useState(run_if || "");
  useEffect(
    () => report([mode, { simple: form, formula }[mode]]),
    [mode, form, formula],
  );
  const bools = table.columns
    .filter((c) => c.value_type === "bool")
    .map((c) => c.name);
  // A name with curly brackets cannot be used in a formula.
  const names = [...table.fields, ...table.columns.map((c) => c.name)].filter(
    (n) => n !== column.name && !/[{}]/.test(n),
  );
  const checks = CHECKS.filter(
    ([, , kind]) => kind !== "bool" || bools.includes(form.field),
  );
  const kind = CHECKS.find(([check]) => check === form.check)[2];
  const set = (change) => setForm({ ...form, ...change });
  return (
    <form
      className={styles.remove}
      onSubmit={(e) => {
        e.preventDefault();
        act(async () => {
          const next =
            mode === "all"
              ? null
              : mode === "simple"
                ? condition(form)
                : formula.trim();
          await api(path, { run_if: next }, "PATCH");
          await saved(
            next
              ? `${column.name} now runs only on the rows that fit.`
              : `${column.name} now runs on every row.`,
          );
        });
      }}
    >
      <h2>When it runs</h2>
      <p>
        Rows that do not fit are skipped and cost nothing. Answers they already
        have stay.
      </p>
      <fieldset className={styles.choices}>
        <legend>Run this column on</legend>
        {[
          ["all", "Every row"],
          ["simple", "Only some rows"],
          ["formula", "Rows that fit a formula"],
        ].map(([value, label]) => (
          <label key={value}>
            <input
              type="radio"
              name="when"
              checked={mode === value}
              onChange={() => setMode(value)}
            />
            {label}
          </label>
        ))}
      </fieldset>
      {mode === "simple" && (
        <div className={links.condition}>
          <label>
            Rows where
            <select
              required
              value={form.field}
              onChange={(e) => {
                const field = e.target.value;
                const keeps = kind !== "bool" || bools.includes(field);
                set({ field, check: keeps ? form.check : "filled" });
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
            Condition
            <select
              value={form.check}
              onChange={(e) => set({ check: e.target.value })}
            >
              {checks.map(([check, label]) => (
                <option key={check} value={check}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          {["text", "number"].includes(kind) && (
            <label>
              Value
              <input
                required
                maxLength={500}
                inputMode={kind === "number" ? "decimal" : undefined}
                value={form.value}
                onChange={(e) => set({ value: e.target.value })}
              />
            </label>
          )}
        </div>
      )}
      {mode === "formula" && (
        <label className={styles.whole}>
          Formula
          <textarea
            required
            rows={2}
            maxLength={2000}
            spellCheck={false}
            placeholder={`{{${names[0] || "column"}}} != "" and LEN({{${names[0] || "column"}}}) > 3`}
            value={formula}
            onChange={(e) => setFormula(e.target.value)}
          />
        </label>
      )}
      <button>Save condition</button>
    </form>
  );
}
