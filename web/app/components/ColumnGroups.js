import { useEffect, useState } from "react";
import api from "../lib/api";
import styles from "./Outreach.module.css";

/** Reuse columns set up in one table on another, without setting them up again. */
export default function ColumnGroups({ act, table, tableId, added }) {
  const base = `/v1/tables/${tableId}/column-groups`;
  const [groups, setGroups] = useState([]);
  const [picked, setPicked] = useState(null);
  const [chosen, setChosen] = useState([]);
  const load = async () => setGroups(await api("/v1/column-groups?limit=500"));
  useEffect(() => {
    act(load);
  }, []);
  const taken = picked?.columns.filter(
    (name) =>
      table.fields.includes(name) || table.columns.some((c) => c.name === name),
  );
  return (
    <div className={styles.split}>
      <div>
        <h2>Add saved columns</h2>
        {!groups.length && (
          <p className={styles.empty}>
            Nothing saved yet. Save columns from any table, then add them all to
            another table at once.
          </p>
        )}
        <ul className={styles.rows}>
          {groups.map((g) => (
            <li key={g.id}>
              <span>
                <strong>{g.name}</strong>
                <br />
                <small>{g.columns.join(", ")}</small>
              </span>
              <button
                aria-pressed={picked?.id === g.id}
                onClick={() => setPicked(g)}
              >
                Choose
              </button>
              <button
                onClick={() =>
                  confirm(
                    `Delete “${g.name}”? Columns already added from it stay.`,
                  ) &&
                  act(async () => {
                    await api("/v1/column-groups/" + g.id, null, "DELETE");
                    if (picked?.id === g.id) setPicked(null);
                    await load();
                  })
                }
              >
                Delete
              </button>
            </li>
          ))}
        </ul>
        {picked && (
          <form
            key={picked.id}
            className={styles.form}
            onSubmit={(e) => {
              e.preventDefault();
              const mapping = Object.fromEntries(new FormData(e.currentTarget));
              act(async () => {
                await api(base + "/" + picked.id, { mapping });
                await added();
              });
            }}
          >
            <h3>Add “{picked.name}” to this table</h3>
            {taken.length ? (
              <p>
                This table already has {taken.join(", ")}, so these columns
                can’t be added here.
              </p>
            ) : (
              <>
                {picked.fields.map((field) => (
                  <label key={field}>
                    Use as {field}
                    <select
                      name={field}
                      required
                      defaultValue={table.fields.includes(field) ? field : ""}
                    >
                      <option value="" disabled>
                        Choose a field
                      </option>
                      {table.fields.map((f) => (
                        <option key={f}>{f}</option>
                      ))}
                    </select>
                  </label>
                ))}
                <p>Nothing is spent until you start a run.</p>
                <button>
                  Add {picked.columns.length}{" "}
                  {picked.columns.length === 1 ? "column" : "columns"}
                </button>
              </>
            )}
          </form>
        )}
      </div>
      <form
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          const { name } = Object.fromEntries(new FormData(form));
          act(async () => {
            await api(base, { name, column_ids: chosen });
            form.reset();
            setChosen([]);
            await load();
          });
        }}
      >
        <h2>Save columns from this table</h2>
        <fieldset className={styles.choice}>
          <legend>Columns to save</legend>
          {table.columns.map((c) => (
            <label key={c.id}>
              <input
                type="checkbox"
                checked={chosen.includes(c.id)}
                onChange={(e) =>
                  setChosen(
                    e.target.checked
                      ? [...chosen, c.id]
                      : chosen.filter((id) => id !== c.id),
                  )
                }
              />
              {c.name}
            </label>
          ))}
          {!table.columns.length && <span>This table has no columns yet.</span>}
        </fieldset>
        <label>
          Name
          <input name="name" required maxLength={120} />
          <small>
            Columns they depend on are saved too. Answers, sources and API keys
            are not.
          </small>
        </label>
        <button disabled={!chosen.length}>Save columns</button>
      </form>
    </div>
  );
}
