import { useEffect, useState } from "react";
import api from "../lib/api";
import { changed as edited, describe, formFor, usedBy } from "../lib/tools";
import { ANSWERS } from "../lib/web";
import AiColumn from "./AiColumn";
import CalculatedColumn from "./CalculatedColumn";
import HttpColumn from "./HttpColumn";
import RunWhen from "./RunWhen";
import SendList from "./SendList";
import styles from "./Tools.module.css";
import WebColumn from "./WebColumn";
import Workflow from "./Workflow";

const FORMS = {
  ai: AiColumn,
  calculated: CalculatedColumn,
  http: HttpColumn,
  web: WebColumn,
};

/** Change a research question or a yes or no rule. */
function QuestionForm({ table, column, save }) {
  const { definition } = column;
  const others = table.columns
    .map((c) => c.name)
    .filter((n) => n !== column.name);
  const web = [definition.source, ...(definition.waterfall || [])].includes(
    "web",
  );
  const [form, setForm] = useState(() =>
    Object.fromEntries(
      ["formula", "prompt", "input_field", "value_type", "depends_on", "params"]
        .filter(
          (key) =>
            key in definition && !(key === "depends_on" && definition.formula),
        )
        .map((key) => [key, definition[key]])
        .concat(web ? [["checker", !!definition.checker]] : []),
    ),
  );
  const set = (key, value) => setForm((f) => ({ ...f, [key]: value }));
  const text = (key) => ({
    value: form[key],
    onChange: (e) => set(key, e.target.value),
  });
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        save(() => edited(definition, form));
      }}
    >
      <h2>What it does</h2>
      {"formula" in form && (
        <label className={styles.whole}>
          Formula
          <textarea required rows={3} spellCheck={false} {...text("formula")} />
        </label>
      )}
      {"prompt" in form && (
        <label className={styles.whole}>
          Question
          <textarea required rows={3} maxLength={1500} {...text("prompt")} />
        </label>
      )}
      {"input_field" in form && (
        <label>
          Input field
          <select {...text("input_field")}>
            {table.fields.map((f) => (
              <option key={f}>{f}</option>
            ))}
          </select>
        </label>
      )}
      {"value_type" in form && (
        <label>
          The answer is
          <select {...text("value_type")}>
            {ANSWERS.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      )}
      {"depends_on" in form && (
        <fieldset className={styles.choices}>
          <legend>Judge from these columns</legend>
          {others.map((name) => (
            <label key={name}>
              <input
                type="checkbox"
                checked={form.depends_on.includes(name)}
                onChange={(e) =>
                  set(
                    "depends_on",
                    e.target.checked
                      ? [...form.depends_on, name]
                      : form.depends_on.filter((n) => n !== name),
                  )
                }
              />
              {name}
            </label>
          ))}
        </fieldset>
      )}
      {Object.entries(form.params || {})
        .filter(([, value]) => typeof value !== "boolean")
        .map(([name, value]) => (
          <label key={name}>
            {name}
            <input
              required
              value={value}
              onChange={(e) =>
                set("params", { ...form.params, [name]: e.target.value })
              }
            />
          </label>
        ))}
      {"checker" in form && (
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
      )}
      {!!column.segments.length && (
        <p>
          {column.segments.join(", ")}{" "}
          {column.segments.length === 1 ? "has its" : "have their"} own version
          of this rule, which stays as it is.
        </p>
      )}
      <button className="primary">Save changes</button>
    </form>
  );
}

function Remove({ act, path, name, done }) {
  const [users, setUsers] = useState();
  const [sure, setSure] = useState(false);
  return (
    <section className={styles.remove}>
      <h2>Delete</h2>
      <p>
        This deletes the column with its answers and their proof from this
        table. The table as it is now stays under Copies, where you can restore
        it.
      </p>
      {users && <p role="status">{users}</p>}
      <div className={styles.buttons}>
        {sure ? (
          <>
            <button
              type="button"
              className={styles.danger}
              onClick={() =>
                act(async () => {
                  await api(
                    `${path}?confirm=${encodeURIComponent(name)}`,
                    null,
                    "DELETE",
                  );
                  await done();
                })
              }
            >
              Delete {name}
            </button>
            <button type="button" onClick={() => setSure(false)}>
              Keep it
            </button>
          </>
        ) : (
          <button
            type="button"
            onClick={() =>
              act(async () => {
                const found = usedBy(await api(path + "/dependencies"));
                setUsers(found);
                setSure(!found);
              })
            }
          >
            Delete column
          </button>
        )}
      </div>
    </section>
  );
}

function Column({ act, table, tableId, column, saved, open, back }) {
  const base = `/v1/tables/${tableId}/columns/${column.id}`;
  const [name, setName] = useState(column.name);
  const kind = formFor(column);
  const Form = FORMS[kind];
  const done = () =>
    saved(
      `${column.name} is saved. Its answers are still the old ones until you start a run.`,
    );
  return (
    <section>
      <div className={styles.buttons}>
        <button type="button" onClick={back}>
          All columns
        </button>
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          act(
            async () => {
              await api(base, { name: name.trim() }, "PATCH");
              await saved(`${column.name} is now called ${name.trim()}.`);
            },
            { name: name.trim() },
          );
        }}
      >
        <h2>{column.name}</h2>
        <p>
          {describe(column)}. A new name is also used in every rule and formula
          that reads this column.
        </p>
        <label>
          Column name
          <input
            required
            maxLength={63}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <button disabled={name.trim() === column.name}>Rename</button>
      </form>
      {Form && (
        <Form
          act={act}
          table={table}
          tableId={tableId}
          editing={column}
          added={done}
        />
      )}
      {["research", "rule"].includes(kind) && (
        <QuestionForm
          table={table}
          column={column}
          save={(build) => {
            act(async () => {
              await api(base, build(), "PUT");
              await done();
            }, column.definition);
          }}
        />
      )}
      {!kind && (
        <p className={styles.quiet}>
          {column.source === "answer"
            ? `Open ${column.definition.column} to change this question.`
            : column.source === "http"
              ? "Only a signed-in workspace owner can see and change what this column asks, because a web address can hold a secret."
              : "What this column looks for cannot be changed here. Add a new column instead, then delete this one."}
        </p>
      )}
      {table.columns.find((c) => c.id === column.id)?.value_type === "list" && (
        <SendList
          act={act}
          table={table}
          tableId={tableId}
          column={column}
          open={open}
        />
      )}
      <RunWhen
        act={act}
        table={table}
        path={base}
        column={column}
        saved={saved}
      />
      <Remove
        act={act}
        path={base}
        name={column.name}
        done={() => saved(`${column.name} is deleted.`)}
      />
    </section>
  );
}

/** Order, hide, rename, change and delete a table's columns. */
export default function Columns({
  act,
  table,
  tableId,
  changed,
  openTable,
  back,
  asWorkflow,
}) {
  const base = `/v1/tables/${tableId}/columns`;
  const [workflow, setWorkflow] = useState(asWorkflow);
  const [columns, setColumns] = useState();
  const [open, setOpen] = useState(null);
  const [said, setSaid] = useState("");

  const load = async () => setColumns(await api(base + "?limit=500"));
  useEffect(() => {
    act(load);
  }, []);
  async function saved(message) {
    await Promise.all([load(), changed()]);
    setOpen(null);
    setSaid(message);
  }
  const set = (column, change) =>
    act(async () => {
      setSaid("");
      await api(`${base}/${column.id}`, change, "PATCH");
      await Promise.all([load(), changed()]);
    });

  const chosen = columns?.find((c) => c.id === open);
  if (chosen)
    return (
      <Column
        key={chosen.id}
        act={act}
        table={table}
        tableId={tableId}
        column={chosen}
        saved={saved}
        open={openTable}
        back={() => setOpen(null)}
      />
    );
  return (
    <section>
      <h2>Columns in {table.name}</h2>
      <div className={styles.views} role="group" aria-label="Show columns as">
        {["List", "Workflow"].map((name, i) => (
          <button
            key={name}
            type="button"
            aria-pressed={workflow === !!i}
            onClick={() => setWorkflow(!!i)}
          >
            {name}
          </button>
        ))}
      </div>
      {!workflow && (
        <p className={styles.quiet}>
          A hidden column still works and is still exported.
        </p>
      )}
      {said && (
        <p className="notice" role="status">
          {said}
        </p>
      )}
      {workflow && columns && (
        <Workflow
          act={act}
          table={table}
          tableId={tableId}
          columns={columns}
          open={(id) => {
            setSaid("");
            setOpen(id);
          }}
        />
      )}
      {!workflow && columns && !columns.length && (
        <p>This table has no columns yet.</p>
      )}
      <ol className={styles.list} hidden={workflow}>
        {columns?.map((column, i) => (
          <li key={column.id}>
            <div>
              <b>{column.name}</b>
              <small>
                {describe(column)}
                {column.run_if && ". Runs only on some rows"}
              </small>
            </div>
            <label>
              <input
                type="checkbox"
                checked={!column.hidden}
                onChange={(e) => set(column, { hidden: !e.target.checked })}
              />
              Show<span className={styles.unseen}> {column.name}</span>
            </label>
            <span className={styles.buttons}>
              <button
                type="button"
                disabled={!i}
                aria-label={`Move ${column.name} left`}
                onClick={() => set(column, { position: i - 1 })}
              >
                Left
              </button>
              <button
                type="button"
                disabled={i === columns.length - 1}
                aria-label={`Move ${column.name} right`}
                onClick={() => set(column, { position: i + 1 })}
              >
                Right
              </button>
              <button
                type="button"
                aria-label={`Edit ${column.name}`}
                onClick={() => {
                  setSaid("");
                  setOpen(column.id);
                }}
              >
                Edit
              </button>
            </span>
          </li>
        ))}
      </ol>
      <div className={styles.buttons}>
        <button type="button" onClick={back}>
          Back to the grid
        </button>
      </div>
    </section>
  );
}
