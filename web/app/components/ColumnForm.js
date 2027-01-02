import { useState } from "react";
import { sampleRule } from "../lib/sample";

export default function ColumnForm({ table, save, simulate, propose }) {
  const [type, setType] = useState(simulate ? "formula" : "research");
  const sample = simulate && table.sample_researched_on;
  const [formula, setFormula] = useState(() =>
    sample ? sampleRule(table) : "",
  );
  const [phrase, setPhrase] = useState("");
  const research = type === "research";
  const [target, setTarget] = useState(
    table.columns.find((c) => c.kind === "reasoning")?.name || "",
  );
  const [source, setSource] = useState("input");
  const [check, setCheck] = useState(true);
  const web = research && source === "web";
  return (
    <form
      className={simulate ? "wide" : undefined}
      onSubmit={(e) => {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.currentTarget));
        if (data.depends_on)
          data.depends_on = data.depends_on.split(",").map((v) => v.trim());
        if (!data.model) delete data.model;
        if (!data.provider) delete data.provider;
        if (web) data.checker = check;
        save(research ? "research" : "reasoning", data);
      }}
    >
      <h2>{simulate ? "Simulate a change" : "Add column"}</h2>
      {simulate ? (
        <label>
          Criterion
          <select
            name="name"
            required
            value={target}
            onChange={(e) => setTarget(e.target.value)}
          >
            {table.columns
              .filter((c) => c.kind === "reasoning")
              .map((c) => (
                <option key={c.id}>{c.name}</option>
              ))}
          </select>
        </label>
      ) : (
        <label>
          Column name
          <input required name="name" placeholder="employees" />
        </label>
      )}
      <label>
        Method
        <select value={type} onChange={(e) => setType(e.target.value)}>
          {!simulate && <option value="research">Research</option>}
          <option value="formula">Formula</option>
          {!sample && <option value="judgement">Model judgement</option>}
        </select>
      </label>
      {research && (
        <>
          <label>
            Source
            <select
              name="source"
              value={source}
              onChange={(e) => setSource(e.target.value)}
            >
              <option value="input">Imported field</option>
              <option value="web">Web</option>
              <option value="pdl">People Data Labs</option>
              <option value="hunter">Hunter</option>
              <option value="apollo">Apollo</option>
            </select>
          </label>
          <label>
            Input field
            <select name="input_field">
              {table.fields.map((f) => (
                <option key={f}>{f}</option>
              ))}
            </select>
          </label>
        </>
      )}
      {type === "formula" ? (
        <>
          {simulate && (
            <label>
              Describe a threshold
              <input
                value={phrase}
                placeholder="at least 500 employees"
                onChange={(e) => setPhrase(e.target.value)}
              />
              <button
                type="button"
                onClick={() => propose(target, phrase, setFormula)}
              >
                Suggest formula
              </button>
            </label>
          )}
          <label>
            Formula
            <input
              name="formula"
              required
              placeholder="employees >= 200"
              value={formula}
              onChange={(e) => setFormula(e.target.value)}
            />
          </label>
        </>
      ) : (
        <>
          <label>
            Question
            <input name="prompt" required placeholder="How many employees?" />
          </label>
          {!research && (
            <label>
              Fact columns, comma separated
              <input name="depends_on" required placeholder="employees" />
            </label>
          )}
          {(!research || web) && (
            <>
              <label>
                Provider
                <select name="provider">
                  <option value="">Configured default</option>
                  <option>openai</option>
                  <option>anthropic</option>
                  <option>adaption</option>
                </select>
              </label>
              <label>
                Model
                <input name="model" placeholder="Configured default" />
              </label>
            </>
          )}
        </>
      )}
      {web && (
        <>
          <fieldset>
            <label>
              <input
                type="checkbox"
                checked={check}
                onChange={(e) => setCheck(e.target.checked)}
                aria-describedby="check-help"
              />
              Check the proof
            </label>
          </fieldset>
          <p id="check-help">
            A second model call judges whether each quote supports the answer.
            It adds a small cost for each row.
          </p>
        </>
      )}
      {simulate && (
        <label>
          Scenario name
          <input
            required
            name="scenario"
            placeholder="Larger companies"
            defaultValue={sample ? "Sample preview" : ""}
          />
        </label>
      )}
      {simulate && (
        <label>
          Accounts you need (optional)
          <input type="number" name="target_count" min="1" step="1" />
        </label>
      )}
      <button>{simulate ? "Preview" : "Add column"}</button>
    </form>
  );
}
