import { useEffect, useState } from "react";
import api from "../lib/api";
import { money } from "../lib/format";
import { example, receiving } from "../lib/links";
import links from "./Links.module.css";
import styles from "./Outreach.module.css";

const OWNER = "Owner session required";

/** An address that a form or another tool can send rows to. */
function Receive({ act, table, tableId }) {
  const base = `/v1/tables/${tableId}/incoming`;
  // undefined while loading, null when nothing is received
  const [mapping, setMapping] = useState();
  const [owner, setOwner] = useState(true);
  const [names, setNames] = useState({});
  const [command, setCommand] = useState("");
  const [copied, setCopied] = useState(false);
  async function load() {
    try {
      const saved = (await api(base)).mapping;
      const arrives = Object.fromEntries(
        Object.entries(saved || {}).map(([name, field]) => [field, name]),
      );
      setMapping(saved);
      setNames(
        Object.fromEntries(
          table.fields.map((f) => [f, saved ? arrives[f] || "" : f]),
        ),
      );
    } catch (error) {
      if (error.message !== OWNER) throw error;
      setOwner(false);
    }
  }
  useEffect(() => {
    act(load);
  }, []);
  if (!owner)
    return (
      <p className={styles.empty}>
        Only a signed-in workspace owner can set up an address that receives
        rows.
      </p>
    );
  if (mapping === undefined) return null;
  return (
    <form
      className={styles.form}
      onSubmit={(e) => {
        e.preventDefault();
        act(async () => {
          const body = { mapping: receiving(names, table.key_field) };
          if (
            mapping &&
            !confirm(
              "Make a new key? Tools that use the current one stop working.",
            )
          )
            return;
          const { path, token } = await api(base, body, "PUT");
          setCommand(example(location.origin, path, token, body.mapping));
          setCopied(false);
          await load();
        });
      }}
    >
      <p>
        Forms, Zapier or your own code can add rows here. A row that is already
        in the table is updated. The key can only send rows, and never read
        them.
      </p>
      {command && (
        <div className="notice" role="status">
          <span>
            This sends one row. Copy it now, because the key isn’t shown again.
          </span>
          <pre className={links.code}>{command}</pre>
          <button
            type="button"
            onClick={() =>
              act(async () => {
                await navigator.clipboard.writeText(command);
                setCopied(true);
              })
            }
          >
            {copied ? "Copied" : "Copy"}
          </button>
        </div>
      )}
      {mapping && !command && (
        <p role="status">
          This table receives rows. Make a new key if you no longer have the
          current one.
        </p>
      )}
      <fieldset className={links.pairs}>
        <legend>What each field is called when it arrives</legend>
        {table.fields.map((field) => (
          <label key={field}>
            <span>{field}</span>
            <input
              maxLength={200}
              required={field === table.key_field}
              placeholder="Not received"
              value={names[field] ?? ""}
              onChange={(e) => setNames({ ...names, [field]: e.target.value })}
            />
          </label>
        ))}
      </fieldset>
      <div className={styles.actions}>
        <button className={mapping ? undefined : "primary"}>
          {mapping ? "Save and make a new key" : "Start receiving rows"}
        </button>
        {mapping && (
          <button
            type="button"
            onClick={() =>
              confirm("Stop receiving rows? The current key stops working.") &&
              act(async () => {
                await api(base, null, "DELETE");
                setCommand("");
                await load();
              })
            }
          >
            Stop receiving
          </button>
        )}
      </div>
    </form>
  );
}

/** Research rows as they arrive, up to a limit for each day. */
function AutoRun({ act, table, tableId }) {
  const base = `/v1/tables/${tableId}/auto-run`;
  const [settings, setSettings] = useState();
  const [member, setMember] = useState(false);
  const [chosen, setChosen] = useState([]);
  const [day, setDay] = useState("");
  const [each, setEach] = useState("");
  async function load() {
    const [saved, me] = await Promise.all([
      api(base),
      // Fails when the app runs without sign-in. Then everyone can change this.
      api("/v1/me").catch(() => null),
    ]);
    setMember(!!me && me.role !== "owner");
    setSettings(saved);
    if (!saved?.column_ids) return;
    setChosen(saved.column_ids);
    setDay(String(Number(saved.daily_budget)));
    setEach(String(Number(saved.cell_budget)));
  }
  useEffect(() => {
    act(load);
  }, []);
  if (settings === undefined) return null;
  const on = !!settings?.column_ids;
  if (!table.columns.length)
    return (
      <p className={styles.empty}>
        This table has no columns to run yet. Add one first.
      </p>
    );
  if (member)
    return (
      <p className={styles.empty}>
        {on
          ? `On, up to ${money(settings.daily_budget)} a day. `
          : "This is off. "}
        Only a workspace owner can change it.
      </p>
    );
  return (
    <form
      className={styles.form}
      onSubmit={(e) => {
        e.preventDefault();
        act(async () => {
          if (!chosen.length) throw new Error("Choose at least one column.");
          await api(
            base,
            { column_ids: chosen, daily_budget: day, cell_budget: each },
            "PUT",
          );
          await load();
        });
      }}
    >
      <p>
        The columns you choose run on every row added from now on, however it
        was added. Rows already in the table are left alone.
      </p>
      {on && (
        <p role="status">
          On, up to {money(settings.daily_budget)} a day.
          {settings.test_mode && " It uses sample answers, as test mode is on."}
        </p>
      )}
      {settings?.reason && (
        <p role="status">Turned off by itself: {settings.reason}</p>
      )}
      <fieldset className={styles.choice}>
        <legend>Columns to run</legend>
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
      </fieldset>
      <label>
        Most to spend in a day ($)
        <input
          type="number"
          min="0.000001"
          step="any"
          required
          value={day}
          onChange={(e) => setDay(e.target.value)}
        />
        <small>
          Rows over the limit wait for the next day, which starts at midnight
          UTC.
        </small>
      </label>
      <label>
        Most to spend on one answer ($)
        <input
          type="number"
          min="0.000001"
          step="any"
          required
          value={each}
          onChange={(e) => setEach(e.target.value)}
        />
      </label>
      <div className={styles.actions}>
        <button className={on ? undefined : "primary"}>
          {on ? "Save changes" : "Turn on"}
        </button>
        {settings && (
          <button
            type="button"
            onClick={() =>
              act(async () => {
                await api(base, null, "DELETE");
                await load();
              })
            }
          >
            Turn off
          </button>
        )}
      </div>
    </form>
  );
}

export default function Automate(props) {
  return (
    <section>
      <h2>New rows</h2>
      <div className={styles.split}>
        <div>
          <h3>Receive rows from other tools</h3>
          <Receive {...props} />
        </div>
        <div>
          <h3>Research new rows automatically</h3>
          <AutoRun {...props} />
        </div>
      </div>
    </section>
  );
}
