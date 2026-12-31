import { useEffect, useState } from "react";
import api from "../lib/api";
import { heading, money, when } from "../lib/format";
import { alertRule, readRule } from "../lib/outreach";
import { SIGNALS, change, columnName, day, watching } from "../lib/signals";
import styles from "./Outreach.module.css";

const ALERTS = [
  ["any", "Any answer changes"],
  ["yes", "An answer becomes yes"],
  ["no", "An answer becomes no"],
  ["above", "A number goes above"],
  ["below", "A number falls below"],
  ["formula", "A formula is true"],
];

export default function Schedule({ table, tableId, act, inspect, added }) {
  const base = "/v1/tables/" + tableId;
  // undefined while loading, null when there is no schedule
  const [schedule, setSchedule] = useState();
  const [alerts, setAlerts] = useState([]);
  const [signal, setSignal] = useState("");
  const [saved, setSaved] = useState("");
  // Only stopping clears the form. Saving keeps it, so its message is heard.
  const [stops, setStops] = useState(0);
  const read = (kind) =>
    api(base + "/alerts?limit=100" + (kind && "&signal=" + kind));
  async function load() {
    setAlerts(await read(signal));
    setSchedule(
      await api(base + "/schedule").catch((error) => {
        if (error.message !== "Unknown schedule") throw error;
        return null;
      }),
    );
  }
  useEffect(() => {
    act(load);
  }, []);
  if (schedule === undefined) return null;
  return (
    <section>
      <h2>Schedule and alerts</h2>
      {schedule && (
        <div className="notice">
          <span>
            Checks this table {schedule.frequency}. Next check{" "}
            {when(schedule.next_run)}, up to {money(schedule.budget)}.
          </span>
          <button
            onClick={() =>
              confirm("Stop checking this table?") &&
              act(async () => {
                await api(base + "/schedule", null, "DELETE");
                await load();
                setSaved("");
                setStops(stops + 1);
              })
            }
          >
            Stop
          </button>
        </div>
      )}
      <div className={styles.split}>
        <Plan
          key={stops}
          table={table}
          tableId={tableId}
          act={act}
          added={added}
          schedule={schedule}
          save={(body) =>
            act(async () => {
              setSaved("");
              await api(base + "/schedule", body, "PUT");
              await load();
              setSaved(
                schedule ? "Your changes are saved." : "Checking is on.",
              );
            })
          }
          saved={saved}
          edited={() => setSaved("")}
        />
        <div>
          <div className={styles.summary}>
            <h3>What changed</h3>
            <select
              aria-label="Kind of change"
              value={signal}
              onChange={(e) => {
                const kind = e.target.value;
                act(async () => {
                  setAlerts(await read(kind));
                  setSignal(kind);
                });
              }}
            >
              <option value="">Every change</option>
              {Object.entries(SIGNALS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </div>
          {!alerts.length && (
            <p className={styles.empty}>
              {signal
                ? "Nothing of this kind yet."
                : "Changes found by a scheduled check appear here. Owners can also get them in Slack, under Integrations in the account menu."}
            </p>
          )}
          <ul className={styles.rows}>
            {alerts.map((a) => {
              const row = table.rows.find((r) => r.id === a.row_id);
              const column = table.columns.find((c) => c.id === a.column_id);
              if (!row || !column) return null;
              const { about, was, is } = change(a, heading(column.name));
              return (
                <li key={a.id}>
                  <span>
                    <strong>{row.inputs[table.fields[0]]}</strong> {about}
                    <br />
                    {was && <s>{was}</s>} {is}
                    {a.signal && (
                      <>
                        <br />
                        <small>
                          {SIGNALS[a.signal]}
                          {a.event_date && `, dated ${day(a.event_date)}`}
                        </small>
                      </>
                    )}
                  </span>
                  <small>{new Date(a.created_at).toLocaleDateString()}</small>
                  <button onClick={() => inspect(row, column)}>
                    See proof
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      </div>
    </section>
  );
}

function Plan({ table, tableId, act, added, schedule, save, saved, edited }) {
  const [chosen, setChosen] = useState(schedule?.column_ids ?? []);
  const [rule, setRule] = useState(readRule(schedule?.alert_if));
  const [watches, setWatches] = useState(
    Object.fromEntries(
      (schedule?.signals ?? []).map((s) => [s.column_id, s.kind]),
    ),
  );
  const [cost, setCost] = useState(null);
  const run = table.run;
  useEffect(() => {
    let current = true;
    setCost(null);
    api("/tables/" + tableId + "/runs/estimate", {
      column_ids: chosen,
      refresh_before: new Date().toISOString(),
    })
      .then((result) => current && setCost(result))
      .catch(() => {});
    return () => {
      current = false;
    };
  }, [chosen, table.columns.length]);
  const number = rule.kind === "above" || rule.kind === "below";
  const watchable = table.columns.filter(
    (c) => c.signals?.length && (!chosen.length || chosen.includes(c.id)),
  );
  return (
    <form
      className={styles.form}
      onChange={edited}
      onSubmit={(e) => {
        e.preventDefault();
        const { frequency, budget, cell_budget } = Object.fromEntries(
          new FormData(e.currentTarget),
        );
        save({
          frequency,
          budget,
          cell_budget,
          column_ids: chosen,
          alert_if: alertRule(rule.kind, rule.text),
          signals: watching(watches, table, chosen),
        });
      }}
    >
      <label>
        Check for changes
        <select name="frequency" defaultValue={schedule?.frequency ?? "weekly"}>
          <option value="daily">Every day</option>
          <option value="weekly">Every week</option>
        </select>
      </label>
      <fieldset className={styles.choice}>
        <legend>Columns to check</legend>
        <label>
          <input
            type="checkbox"
            checked={!chosen.length}
            onChange={() => setChosen([])}
          />
          All of them
        </label>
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
            {heading(c.name)}
          </label>
        ))}
      </fieldset>
      {!!watchable.length && (
        <fieldset className={styles.watch}>
          <legend>What each column is about</legend>
          {watchable.map((c) => (
            <label key={c.id}>
              {heading(c.name)}
              <select
                value={watches[c.id] ?? ""}
                onChange={(e) =>
                  setWatches({ ...watches, [c.id]: e.target.value })
                }
              >
                <option value="">Any change</option>
                {c.signals.map((kind) => (
                  <option key={kind} value={kind}>
                    {SIGNALS[kind]}
                  </option>
                ))}
              </select>
            </label>
          ))}
          <small>
            You get one alert per event, even when several articles report it,
            and only with a source. New hires and promotions come from the
            person’s own work history.
          </small>
        </fieldset>
      )}
      <Question
        add={(question) =>
          act(async () => {
            const taken = [
              ...table.fields,
              ...table.columns.map((c) => c.name),
            ];
            const { id } = await api(`/v1/tables/${tableId}/research`, {
              name: columnName(question, taken),
              prompt: question,
              input_field: table.key_field || table.fields[0],
              value_type: "bool",
              source: "web",
              checker: true,
            });
            setWatches({ ...watches, [id]: "question" });
            if (chosen.length) setChosen([...chosen, id]);
            await added();
          })
        }
      />
      <label>
        Most to spend each time ($)
        <input
          type="number"
          name="budget"
          min="0"
          step="any"
          required
          defaultValue={Number(schedule?.budget ?? run?.budget ?? 0)}
        />
        {cost && (
          <small>
            {cost.estimated_cost === null
              ? "The cost can’t be estimated, because some columns have no set price."
              : `Checking every answer again costs about ${money(cost.estimated_cost)}${
                  Number(cost.highest_cost) > Number(cost.estimated_cost)
                    ? `, and at most about ${money(cost.highest_cost)}`
                    : ""
                }.`}
          </small>
        )}
      </label>
      <label>
        Most to spend on one answer ($)
        <input
          type="number"
          name="cell_budget"
          min="0"
          step="any"
          required
          defaultValue={Number(schedule?.cell_budget ?? run?.cell_budget ?? 0)}
        />
      </label>
      <label>
        Tell me when
        <select
          value={rule.kind}
          onChange={(e) => setRule({ kind: e.target.value, text: "" })}
        >
          {ALERTS.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      {(number || rule.kind === "formula") && (
        <label>
          {number ? "Number" : "Formula, using old and new"}
          <input
            type={number ? "number" : "text"}
            step="any"
            required
            maxLength={900}
            placeholder={number ? "200" : "old < 100 and new >= 100"}
            value={rule.text}
            onChange={(e) => setRule({ ...rule, text: e.target.value })}
          />
        </label>
      )}
      <button>{schedule ? "Save changes" : "Start checking"}</button>
      <p role="status">
        {saved && `${saved} Next check ${when(schedule.next_run)}.`}
      </p>
    </form>
  );
}

/** Something to watch for in the person's own words. It becomes a yes or no column. */
function Question({ add }) {
  const [text, setText] = useState("");
  const question = text.trim();
  return (
    <div className={styles.own}>
      <label>
        Watch for something else
        <input
          maxLength={1500}
          placeholder="Has this company opened a new office?"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <small>
          A yes or no question. You get an alert when the answer becomes yes.
        </small>
      </label>
      <button
        type="button"
        disabled={!question}
        onClick={async () => {
          await add(question);
          setText("");
        }}
      >
        Add this question
      </button>
    </div>
  );
}
