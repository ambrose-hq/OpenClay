import { useEffect, useState } from "react";
import api, { isMember } from "../lib/api";
import { when } from "../lib/format";
import links from "./Links.module.css";
import styles from "./Tools.module.css";

const PARTS = [
  ["columns", "Only its columns"],
  ["rows", "Columns and rows"],
  ["answers", "Columns, rows and answers with their proof"],
];

/** One saved version, which can become a table again or be deleted for good. */
function Version({ act, path, version, table, open, reload, member }) {
  const [step, setStep] = useState("");
  const [name, setName] = useState(`${table.name} restored`);
  return (
    <li>
      <div>
        <b>{version.reason.replace(/ 1 rows$/, " 1 row")}</b>
        <small>
          Saved just before that, {when(version.created_at)}
          {version.actor && `, by ${version.actor}`}
        </small>
      </div>
      {!step && (
        <span className={styles.buttons}>
          <button type="button" onClick={() => setStep("restore")}>
            Restore
          </button>
          {!member && (
            <button type="button" onClick={() => setStep("delete")}>
              Delete
            </button>
          )}
        </span>
      )}
      {step === "restore" && (
        <form
          className={links.restore}
          onSubmit={(e) => {
            e.preventDefault();
            act(async () =>
              open((await api(path + "/restore", { name })).table_id),
            );
          }}
        >
          <label>
            Name of the restored table
            <input
              autoFocus
              required
              maxLength={200}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <span className={styles.buttons}>
            <button className="primary">Restore as a new table</button>
            <button type="button" onClick={() => setStep("")}>
              Cancel
            </button>
          </span>
        </form>
      )}
      {step === "delete" && (
        <span className={styles.buttons}>
          <button
            type="button"
            className={styles.danger}
            onClick={() =>
              act(async () => {
                await api(path, null, "DELETE");
                await reload();
              })
            }
          >
            Delete this version for good
          </button>
          <button type="button" onClick={() => setStep("")}>
            Keep it
          </button>
        </span>
      )}
    </li>
  );
}

/** Copy the table, or bring back how it was before a change. */
export default function Copies({ act, table, tableId, open, back }) {
  const base = "/v1/tables/" + tableId;
  const [versions, setVersions] = useState();
  const [name, setName] = useState(`${table.name} copy`);
  const [part, setPart] = useState("answers");
  const [member, setMember] = useState(false);
  const load = async () => {
    setMember(await isMember());
    setVersions(await api(base + "/versions?limit=500"));
  };
  useEffect(() => {
    act(load);
  }, []);
  return (
    <section>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          act(async () => {
            const { table_id } = await api(base + "/copy", {
              name,
              include_rows: part !== "columns",
              include_answers: part === "answers",
            });
            await open(table_id);
          });
        }}
      >
        <h2>Copy {table.name}</h2>
        <p>
          The copy is a table of its own. Copying is free. Schedules, automatic
          runs, emails and live links stay with this table.
        </p>
        <label>
          Name of the copy
          <input
            required
            maxLength={200}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <fieldset className={styles.choices}>
          <legend>What to copy</legend>
          {PARTS.map(([value, label]) => (
            <label key={value}>
              <input
                type="radio"
                name="part"
                checked={part === value}
                onChange={() => setPart(value)}
              />
              {label}
            </label>
          ))}
        </fieldset>
        <button className="primary">Make a copy</button>
      </form>
      <div className={links.part}>
        <h2>Earlier versions</h2>
        <p>
          The table is saved just before columns or rows are deleted, rows are
          merged, a column is changed, or 100 or more rows are imported. The
          latest 10 versions are kept. When another system sends 100 or more
          rows, one version a day is saved, and 10 of those are kept too.
          Restoring makes a new table, so this one stays as it is.
        </p>
        {versions && !versions.length && <p>There are no versions yet.</p>}
        {versions?.length > 0 && (
          <ul className={styles.list}>
            {versions.map((version) => (
              <Version
                key={version.id}
                act={act}
                path={`${base}/versions/${version.id}`}
                version={version}
                table={table}
                open={open}
                reload={load}
                member={member}
              />
            ))}
          </ul>
        )}
      </div>
      <div className={styles.buttons}>
        <button type="button" onClick={back}>
          Back to the grid
        </button>
      </div>
    </section>
  );
}
