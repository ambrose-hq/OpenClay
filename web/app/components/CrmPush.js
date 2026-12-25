import { useState } from "react";
import api from "../lib/api";
import {
  buildPush,
  cameFrom,
  CRMS,
  needsId,
  PLACES,
  pushed,
  suggest,
} from "../lib/crm";
import { heading } from "../lib/format";
import { useConnected } from "./CrmImport";
import styles from "./CrmPush.module.css";
import outreach from "./Outreach.module.css";

/** Send answers from the table back to the companies in a CRM. */
export default function CrmPush({ act, table, tableId, account }) {
  const saved = useConnected(account.menu);
  // A table that came from a CRM most likely goes back to it.
  const [provider, setProvider] = useState(
    Object.keys(CRMS).find((p) => cameFrom(table, p)) || "hubspot",
  );
  const [chosen, setChosen] = useState([]);
  const [places, setPlaces] = useState({});
  const [only, setOnly] = useState("");
  const [site, setSite] = useState(
    table.fields.find((f) => /domain|website|url/i.test(f)) || table.key_field,
  );
  const [create, setCreate] = useState(true);
  const [said, setSaid] = useState("");
  const label = CRMS[provider];
  const { place, help } = PLACES[provider];
  const verdicts = table.columns.filter((c) => c.value_type === "bool");
  const filter = table.columns.find((c) => c.name === only);
  const count = table.rows.filter(
    (row) => !filter || row.values[filter.id] === true,
  ).length;

  function send(e) {
    e.preventDefault();
    act(async () => {
      setSaid("");
      const body = buildPush(provider, { chosen, places, only, site, create });
      const does = needsId(provider)
        ? "Companies that are no longer there are skipped."
        : "Companies that are not there yet are added.";
      if (
        !confirm(
          `Send ${chosen.map(heading).join(", ")} for up to ${count.toLocaleString("en-US")} ${count === 1 ? "row" : "rows"} to ${label}? This replaces what is there now. ${does}`,
        )
      )
        return;
      const path = `/v1/tables/${tableId}/push/${provider}`;
      setSaid(pushed(provider, await api(path, body)));
    });
  }

  let form;
  if (saved === undefined) form = null;
  else if (saved === null)
    form = (
      <p className={outreach.empty}>
        Only a signed-in workspace owner can send answers to a CRM.
      </p>
    );
  else if (!saved.includes(provider))
    form = (
      <div className={outreach.actions}>
        <button type="button" onClick={account.open}>
          Connect {label}
        </button>
        <span>{label} is not connected yet.</span>
      </div>
    );
  else if (needsId(provider) && !cameFrom(table, provider))
    form = (
      <p className={outreach.empty}>
        This works for tables that came from {label}, so that each answer goes
        back to the right company. Bring your companies in under Start a list
        first.
      </p>
    );
  else if (!table.columns.length)
    form = <p className={outreach.empty}>This table has no answers yet.</p>;
  else
    form = (
      <form className={outreach.form} onSubmit={send}>
        <fieldset>
          <legend>What to send, and where it goes in {label}</legend>
          <ul className={styles.columns}>
            {table.columns.map(({ id, name }) => {
              const on = chosen.includes(name);
              return (
                <li key={id}>
                  <label>
                    <input
                      type="checkbox"
                      checked={on}
                      onChange={() =>
                        setChosen(
                          on
                            ? chosen.filter((n) => n !== name)
                            : [...chosen, name],
                        )
                      }
                    />
                    {heading(name)}
                  </label>
                  {on && (
                    <input
                      required
                      autoComplete="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      aria-label={`${label} ${place} for ${heading(name)}`}
                      placeholder={`${label} ${place}`}
                      value={places[name] ?? suggest(provider, name)}
                      onChange={(e) =>
                        setPlaces({ ...places, [name]: e.target.value })
                      }
                    />
                  )}
                </li>
              );
            })}
          </ul>
        </fieldset>
        <small>{help}</small>
        {provider === "hubspot" && (
          <label className={styles.check}>
            <input
              type="checkbox"
              checked={create}
              onChange={(e) => setCreate(e.target.checked)}
            />
            Make properties that HubSpot does not have yet
          </label>
        )}
        {!needsId(provider) && (
          <label>
            Find each company by its website in
            <select value={site} onChange={(e) => setSite(e.target.value)}>
              {table.fields.map((f) => (
                <option key={f} value={f}>
                  {heading(f)}
                </option>
              ))}
            </select>
          </label>
        )}
        {!!verdicts.length && (
          <label>
            Which rows
            <select value={only} onChange={(e) => setOnly(e.target.value)}>
              <option value="">Every row</option>
              {verdicts.map(({ id, name }) => (
                <option key={id} value={name}>
                  Only where {heading(name)} is yes
                </option>
              ))}
            </select>
          </label>
        )}
        <p className={outreach.hint}>
          Empty answers and answers whose proof was not accepted are not sent,
          so what {label} has there stays.
        </p>
        <button>Send to {label}</button>
      </form>
    );

  return (
    <div className={outreach.block + " " + outreach.stack}>
      <h3>Your CRM</h3>
      <p className={outreach.empty}>
        Send answers back to the companies in your CRM.
      </p>
      {saved !== null && (
        <label className={styles.crm}>
          CRM
          <select
            value={provider}
            onChange={(e) => {
              setProvider(e.target.value);
              // Each CRM has its own names.
              setPlaces({});
              setSaid("");
            }}
          >
            {Object.entries(CRMS).map(([value, text]) => (
              <option key={value} value={value}>
                {text}
              </option>
            ))}
          </select>
        </label>
      )}
      {form}
      {said && (
        <p className="notice" role="status">
          {said}
        </p>
      )}
    </div>
  );
}
