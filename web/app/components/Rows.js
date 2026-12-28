import { useEffect, useState } from "react";
import api, { isMember } from "../lib/api";
import { problemText } from "../lib/imports";
import { edits, findRows, newRow, rowName } from "../lib/tools";
import styles from "./Tools.module.css";

const MOST = 50;
const count = (n) => `${n.toLocaleString()} ${n === 1 ? "row" : "rows"}`;

function removed({ remove_ids, discarded_cells }) {
  const rows = remove_ids.length;
  const answers = discarded_cells.length;
  return (
    (rows === 1 ? "the other row" : `the other ${rows} rows`) +
    (answers ? ` and ${answers} ${answers === 1 ? "answer" : "answers"}` : "") +
    (rows + answers === 1 ? " is" : " are")
  );
}

/** The imported values of one row, or of a new one. */
function RowForm({ fields, keyField, row, save, cancel }) {
  const [form, setForm] = useState(() =>
    Object.fromEntries(fields.map((f) => [f, String(row?.inputs[f] ?? "")])),
  );
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        save(form);
      }}
    >
      <h2>{row ? rowName(row, fields) : "Add a row"}</h2>
      {row && (
        <p>
          Answers that used a value you change are marked out of date until the
          next run.
        </p>
      )}
      {fields.map((field, i) => (
        <label key={field}>
          {field}
          <input
            autoFocus={!i}
            required={field === keyField}
            value={form[field]}
            onChange={(e) => setForm({ ...form, [field]: e.target.value })}
          />
        </label>
      ))}
      <div className={styles.buttons}>
        <button className="primary">{row ? "Save row" : "Add row"}</button>
        <button type="button" onClick={cancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

/** Find rows that repeat, and merge them after showing what is kept. */
function Duplicates({ act, table, base, merged }) {
  const [field, setField] = useState(table.key_field);
  const [match, setMatch] = useState("text");
  const [groups, setGroups] = useState();
  const [plan, setPlan] = useState();
  const byId = new Map(table.rows.map((row) => [row.id, row]));
  const clear = () => {
    setGroups();
    setPlan();
  };
  const body = (group, keep_id) => ({
    row_ids: group.row_ids,
    field,
    match,
    keep_id,
  });
  const preview = (group, keep) =>
    act(async () =>
      setPlan({
        group,
        ...(await api(base + "/merge/preview", body(group, keep))),
      }),
    );
  return (
    <section className={styles.part}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          setPlan();
          act(async () =>
            setGroups(
              await api(
                `${base}/duplicates?limit=${MOST}&match=${match}&field=${encodeURIComponent(field)}`,
              ),
            ),
          );
        }}
      >
        <h2>Find duplicates</h2>
        <label>
          Rows with the same
          <select
            value={field}
            onChange={(e) => {
              clear();
              setField(e.target.value);
            }}
          >
            {table.fields.map((f) => (
              <option key={f}>{f}</option>
            ))}
          </select>
        </label>
        <label>
          Compare as
          <select
            value={match}
            onChange={(e) => {
              clear();
              setMatch(e.target.value);
            }}
          >
            <option value="text">Text, ignoring capitals</option>
            <option value="domain">A website</option>
          </select>
        </label>
        <button>Find duplicates</button>
      </form>
      {groups && !groups.length && <p role="status">No duplicates found.</p>}
      {groups?.length > 0 && (
        <ul className={styles.list}>
          {groups.map((group) => {
            const chosen = plan?.group === group && plan;
            return (
              <li key={group.key} className={styles.group}>
                <b>{group.key}</b>
                <fieldset className={styles.choices}>
                  <legend>Which row do you want to keep?</legend>
                  {group.row_ids.map((id) => (
                    <label key={id}>
                      <input
                        type="radio"
                        name={"keep " + group.key}
                        checked={chosen?.keep_id === id}
                        onChange={() => preview(group, id)}
                      />
                      {byId.has(id)
                        ? table.fields
                            .map((f) => byId.get(id).inputs[f])
                            .filter(Boolean)
                            .join(", ")
                        : "Row " + id}
                    </label>
                  ))}
                </fieldset>
                {chosen && (
                  <>
                    <p>
                      Its blank fields are filled in from the others. Then{" "}
                      {removed(chosen)} deleted.
                    </p>
                    {Object.entries(chosen.conflicts).map(([name, others]) => (
                      <p key={name}>
                        {name} stays <b>{chosen.inputs[name]}</b>, not{" "}
                        {others.map((o) => o.value).join(", ")}.
                      </p>
                    ))}
                    <div className={styles.buttons}>
                      <button
                        type="button"
                        className="primary"
                        onClick={() =>
                          act(async () => {
                            await api(base + "/merge", {
                              ...body(group, chosen.keep_id),
                              approval: chosen.approval,
                            });
                            setGroups((all) => all.filter((g) => g !== group));
                            setPlan();
                            await merged();
                          })
                        }
                      >
                        Merge {count(group.row_ids.length)}
                      </button>
                    </div>
                  </>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

/** Find, add, change, merge and delete rows. */
export default function Rows({ act, table, tableId, changed, back }) {
  const base = `/v1/tables/${tableId}/rows`;
  const { fields, key_field, rows } = table;
  const [find, setFind] = useState("");
  const [picked, setPicked] = useState([]);
  const [sure, setSure] = useState(false);
  const [forGood, setForGood] = useState(false);
  const [member, setMember] = useState(false);
  const [open, setOpen] = useState(null);
  const [said, setSaid] = useState("");
  const found = findRows(rows, find);
  const editing = rows.find((row) => row.id === open);
  useEffect(() => {
    isMember().then(setMember);
  }, []);

  async function finish(message) {
    await changed();
    setOpen(null);
    setPicked([]);
    setSure(false);
    setForGood(false);
    setSaid(message);
  }
  function save(form) {
    act(async () => {
      if (editing) {
        const inputs = edits(editing, form);
        if (Object.keys(inputs).length)
          await api(`${base}/${editing.id}`, { inputs }, "PATCH");
        return finish("Row saved.");
      }
      const result = await api(
        `/v1/tables/${tableId}/import`,
        newRow(fields, key_field, form),
      );
      if (result.invalid_rows.length)
        throw new Error(problemText(result.invalid_rows[0].reason));
      if (!result.inserted)
        throw new Error(`${form[key_field]} is already in this table.`);
      await finish("Row added.");
    });
  }

  if (open)
    return (
      <RowForm
        key={open}
        fields={fields}
        keyField={key_field}
        row={editing}
        save={save}
        cancel={() => setOpen(null)}
      />
    );
  return (
    <section>
      <h2>Rows in {table.name}</h2>
      {said && (
        <p className="notice" role="status">
          {said}
        </p>
      )}
      <div className={styles.bar}>
        <input
          type="search"
          aria-label="Find a row"
          placeholder="Find a row"
          value={find}
          onChange={(e) => {
            setFind(e.target.value);
            setPicked([]);
            setSure(false);
          }}
        />
        <button type="button" onClick={() => setOpen("new")}>
          Add a row
        </button>
        {sure ? (
          <>
            <button
              type="button"
              className={styles.danger}
              onClick={() =>
                act(async () => {
                  await api(base + "/delete", {
                    row_ids: picked,
                    permanent: forGood,
                  });
                  await finish(`${count(picked.length)} deleted.`);
                })
              }
            >
              Delete {count(picked.length)}
              {forGood && " for good"}
            </button>
            <button type="button" onClick={() => setSure(false)}>
              Keep {picked.length === 1 ? "it" : "them"}
            </button>
          </>
        ) : (
          <button
            type="button"
            disabled={!picked.length}
            onClick={() => setSure(true)}
          >
            Delete {picked.length ? count(picked.length) : "rows"}
          </button>
        )}
      </div>
      {sure && (
        <div className={styles.quiet}>
          <p role="status">
            Their answers and proof in this table are deleted too, and emails
            still waiting for them are cancelled.{" "}
            {forGood
              ? "They are also removed from the saved versions of this table and from accounts you shared with other workspaces, so nobody can restore them."
              : "The table as it is now stays under Copies, where you can restore it."}
          </p>
          {!member && (
            <label className={styles.check}>
              <input
                type="checkbox"
                checked={forGood}
                onChange={(e) => setForGood(e.target.checked)}
              />
              Delete them from saved versions and shared accounts too
            </label>
          )}
        </div>
      )}
      <ul className={styles.list}>
        {found.slice(0, MOST).map((row) => {
          const name = rowName(row, fields);
          const rest = fields.map((f) => row.inputs[f]).filter(Boolean);
          return (
            <li key={row.id}>
              <label>
                <input
                  type="checkbox"
                  checked={picked.includes(row.id)}
                  onChange={(e) => {
                    setSure(false);
                    setPicked(
                      e.target.checked
                        ? [...picked, row.id]
                        : picked.filter((id) => id !== row.id),
                    );
                  }}
                />
                <span>
                  <b>{name}</b>
                  <small>{rest.filter((v) => v !== name).join(", ")}</small>
                </span>
              </label>
              <span className={styles.buttons}>
                <button
                  type="button"
                  aria-label={`Edit ${name}`}
                  onClick={() => {
                    setSaid("");
                    setOpen(row.id);
                  }}
                >
                  Edit
                </button>
              </span>
            </li>
          );
        })}
      </ul>
      <p className={styles.quiet}>
        {!found.length
          ? find
            ? `Nothing matches “${find}”.`
            : "This table has no rows yet."
          : found.length > MOST
            ? `Showing ${MOST} of ${count(found.length)}. Type to find others.`
            : count(found.length)}
      </p>
      <Duplicates
        act={act}
        table={table}
        base={base}
        merged={() => finish("Rows merged.")}
      />
      <div className={styles.buttons}>
        <button type="button" onClick={back}>
          Back to the grid
        </button>
      </div>
    </section>
  );
}
