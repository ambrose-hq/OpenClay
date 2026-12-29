import { useEffect, useRef, useState } from "react";
import api from "../lib/api";
import { insertAt } from "../lib/http";
import { ANSWERS, blank, buildWeb, MOST, webForm } from "../lib/web";
import styles from "./AiColumn.module.css";

function AnswerType(props) {
  return (
    <label>
      The answer is
      <select {...props}>
        {ANSWERS.map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
    </label>
  );
}

/** Ask the web about each row, for one answer or for several at once. */
export default function WebColumn({
  act,
  table,
  tableId,
  added,
  editing,
  report,
}) {
  const names = [...table.fields, ...table.columns.map((c) => c.name)].filter(
    (n) => n !== editing?.name,
  );
  const [form, setForm] = useState(() =>
    editing
      ? webForm(editing.definition)
      : {
          name: "",
          prompt: "",
          input_field: table.key_field || table.fields[0],
          value_type: "string",
          several: false,
          answers: [blank(), blank()],
          checker: true,
          provider: "",
          model: "",
        },
  );
  const cursor = useRef(0);
  useEffect(() => report?.(form), [form]);
  const set = (field, value) => setForm((f) => ({ ...f, [field]: value }));
  const text = (field) => ({
    value: form[field],
    onChange: (e) => set(field, e.target.value),
  });
  const answer = (i, field) => ({
    value: form.answers[i][field],
    onChange: (e) =>
      set(
        "answers",
        form.answers.map((a, at) =>
          at === i ? { ...a, [field]: e.target.value } : a,
        ),
      ),
  });

  function add(e) {
    e.preventDefault();
    act(async () => {
      const body = buildWeb(form, names, editing?.definition);
      if (editing)
        await api(`/v1/tables/${tableId}/columns/${editing.id}`, body, "PUT");
      else await api(`/v1/tables/${tableId}/research`, body);
      await added();
    });
  }

  return (
    <div className={styles.split}>
      <form className={styles.form} onSubmit={add}>
        <h2>{editing ? "What it does" : "Ask the web"}</h2>
        <p>
          It searches the web for each row, and keeps the page and the exact
          quote behind every answer.
          {form.several &&
            " The questions share a search, and each answer gets its own column."}
        </p>
        <fieldset>
          <legend>How much do you want to know?</legend>
          {["One answer", "Several answers"].map((label, i) => (
            <label key={label}>
              <input
                type="radio"
                name="several"
                checked={form.several === !!i}
                onChange={() => set("several", !!i)}
              />
              {label}
            </label>
          ))}
        </fieldset>
        <label className={styles.whole}>
          {form.several ? "What are the questions about?" : "Question"}
          <textarea
            required
            rows={form.several ? 2 : 3}
            maxLength={1500}
            placeholder={
              form.several
                ? "The company's leadership and history"
                : "Which industries does this company sell to?"
            }
            {...text("prompt")}
            onSelect={(e) => {
              cursor.current = e.target.selectionStart;
            }}
          />
        </label>
        <label>
          Insert a column
          <select
            value=""
            onChange={(e) => {
              const name = e.target.value;
              set("prompt", insertAt(form.prompt, cursor.current, name));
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
          The company is in
          <select {...text("input_field")}>
            {table.fields.map((f) => (
              <option key={f}>{f}</option>
            ))}
          </select>
        </label>
        {form.several ? (
          <>
            {form.answers.map((a, i) => (
              <fieldset key={i} className={styles.part}>
                <legend>Question {i + 1}</legend>
                <label className={styles.whole}>
                  What should it find?
                  <input
                    required
                    maxLength={300}
                    placeholder={
                      ["Who is the chief executive?", "When was it founded?"][i]
                    }
                    {...answer(i, "prompt")}
                  />
                </label>
                <AnswerType {...answer(i, "value_type")} />
                <label>
                  Column name
                  <input
                    required
                    maxLength={63}
                    readOnly={a.saved}
                    placeholder={["Chief executive", "Founded"][i]}
                    {...answer(i, "name")}
                  />
                </label>
                {form.answers.length > 2 && (
                  <button
                    type="button"
                    onClick={() =>
                      set(
                        "answers",
                        form.answers.filter((_, at) => at !== i),
                      )
                    }
                  >
                    Remove question {i + 1}
                  </button>
                )}
              </fieldset>
            ))}
            <div className={styles.actions}>
              <button
                type="button"
                disabled={form.answers.length === MOST}
                onClick={() => set("answers", [...form.answers, blank()])}
              >
                Add a question
              </button>
            </div>
          </>
        ) : (
          <AnswerType {...text("value_type")} />
        )}
        {!editing && (
          <label>
            {form.several ? "Name for the full list" : "Column name"}
            <input
              required
              maxLength={63}
              placeholder={form.several ? "Company facts" : "Industries"}
              {...text("name")}
            />
          </label>
        )}
        <fieldset>
          <label>
            <input
              type="checkbox"
              checked={form.checker}
              onChange={(e) => set("checker", e.target.checked)}
            />
            Check the proof with a second model
          </label>
        </fieldset>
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
          <button className="primary">
            {editing
              ? "Save changes"
              : form.several
                ? `Add ${form.answers.length + 1} columns`
                : "Add column"}
          </button>
        </div>
      </form>
    </div>
  );
}
