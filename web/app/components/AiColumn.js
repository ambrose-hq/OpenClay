import { useRef, useState } from "react";
import { buildAi, columnName, example, KINDS } from "../lib/ai";
import api from "../lib/api";
import { insertAt, show } from "../lib/http";
import styles from "./AiColumn.module.css";

const TRIED = 3;

/** Let a model write a column from what the table already holds. */
export default function AiColumn({ act, table, tableId, added }) {
  const base = `/v1/tables/${tableId}/ai`;
  const names = [...table.fields, ...table.columns.map((c) => c.name)];
  const [form, setForm] = useState({
    name: "",
    kind: "text",
    instruction: "",
    choices: "",
    lowest: "0",
    highest: "100",
    provider: "",
    model: "",
  });
  const [tried, setTried] = useState();
  const element = useRef();
  const cursor = useRef(0);

  function set(field, value) {
    setForm((f) => ({ ...f, [field]: value }));
    // Old answers say nothing about a changed instruction.
    if (field !== "name") setTried();
  }
  const text = (field) => ({
    value: form[field],
    onChange: (e) => set(field, e.target.value),
  });

  function attempt() {
    act(async () => {
      const row_ids = table.rows.slice(0, TRIED).map((r) => r.id);
      setTried(await api(base + "/try", { ...buildAi(form, names), row_ids }));
    });
  }

  function add(e) {
    e.preventDefault();
    act(async () => {
      const name = columnName(form.name);
      if (!name) throw new Error("Start the column name with a letter.");
      await api(base, { ...buildAi(form, names), name });
      await added();
    });
  }

  const title = (id) =>
    table.rows.find((r) => r.id === id)?.inputs[table.fields[0]] || "Row " + id;

  return (
    <div className={styles.split}>
      <form ref={element} className={styles.form} onSubmit={add}>
        <h2>Let AI write a column</h2>
        <p>
          It works only from the columns you insert. To look something up on the
          web, add a research column first.
        </p>
        <fieldset>
          <legend>What should it do?</legend>
          {KINDS.map(([kind, label]) => (
            <label key={kind}>
              <input
                type="radio"
                name="kind"
                checked={form.kind === kind}
                onChange={() => set("kind", kind)}
              />
              {label}
            </label>
          ))}
        </fieldset>
        <label className={styles.whole}>
          Instruction
          <textarea
            required
            rows={4}
            maxLength={4000}
            placeholder={example(form.kind, names[0])}
            {...text("instruction")}
            onSelect={(e) => {
              cursor.current = e.target.selectionStart;
            }}
          />
        </label>
        <label className={styles.whole}>
          Insert a column
          <select
            value=""
            onChange={(e) => {
              const name = e.target.value;
              set(
                "instruction",
                insertAt(form.instruction, cursor.current, name),
              );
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
        {form.kind === "category" && (
          <label className={styles.whole}>
            Categories, one on each line
            <textarea
              required
              rows={4}
              placeholder={"Good fit\nMaybe\nPoor fit"}
              {...text("choices")}
            />
          </label>
        )}
        {form.kind === "score" && (
          <>
            <label>
              Lowest score
              <input required type="number" step="any" {...text("lowest")} />
            </label>
            <label>
              Highest score
              <input required type="number" step="any" {...text("highest")} />
            </label>
          </>
        )}
        <label className={styles.whole}>
          Column name
          <input
            required
            maxLength={63}
            placeholder="Opening line"
            {...text("name")}
          />
        </label>
        <details className={styles.whole}>
          <summary>Choose the AI model</summary>
          <div>
            <label>
              Provider
              <select {...text("provider")}>
                <option value="">Configured default</option>
                <option value="openai">OpenAI</option>
                <option value="anthropic">Anthropic</option>
                <option value="adaption">Adaption</option>
              </select>
            </label>
            <label>
              Model
              <input placeholder="Configured default" {...text("model")} />
            </label>
          </div>
        </details>
        <div className={styles.actions}>
          <button
            type="button"
            className={tried ? undefined : "primary"}
            disabled={!form.instruction.trim() || !table.rows.length}
            onClick={attempt}
          >
            Try it on {Math.min(TRIED, table.rows.length) || "a"}{" "}
            {table.rows.length === 1 ? "row" : "rows"}
          </button>
          <button className={tried ? "primary" : undefined}>Add column</button>
        </div>
      </form>
      {tried && (
        <section className={styles.result} aria-live="polite">
          <h2>What it wrote</h2>
          <dl className={styles.answers}>
            {tried.answers.map(({ row_id, value }) => (
              <div key={row_id}>
                <dt>{title(row_id)}</dt>
                {value === null ? (
                  <dd className={styles.blank}>
                    Left blank, because a value is missing or the answer broke
                    your rules.
                  </dd>
                ) : (
                  <dd>
                    {Array.isArray(value)
                      ? value.map(show).join(", ")
                      : value === true
                        ? "Yes"
                        : value === false
                          ? "No"
                          : String(value)}
                  </dd>
                )}
              </div>
            ))}
          </dl>
          <p className={styles.cost}>
            {tried.test_mode
              ? "Test mode is on, so these are sample answers."
              : `This try cost $${Number(tried.cost).toFixed(4)}. Nothing is saved yet.`}
          </p>
        </section>
      )}
    </div>
  );
}
