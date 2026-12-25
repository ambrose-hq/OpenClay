import { useEffect, useState } from "react";
import api from "../lib/api";
import {
  buildPush,
  cameFrom,
  CRMS,
  needsId,
  placeFor,
  PLACES,
  pushAll,
  pushed,
  suggest,
} from "../lib/crm";
import { heading } from "../lib/format";
import { useConnected } from "./CrmImport";
import styles from "./CrmPush.module.css";
import outreach from "./Outreach.module.css";

/** Where one column goes: a field from the CRM's list, or a name when there is none. */
function Place({ label, fields, fresh, value, choose }) {
  const shared = {
    required: true,
    "aria-label": label,
    value,
    onChange: (e) => choose(e.target.value),
  };
  if (!fields)
    return (
      <input
        {...shared}
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
      />
    );
  return (
    <select {...shared}>
      <option value="">Choose…</option>
      {fresh && !fields.some((f) => f.key === fresh) && (
        <option value={fresh}>New property: {heading(fresh)}</option>
      )}
      {fields.map((f) => (
        <option key={f.key} value={f.key}>
          {f.label}
        </option>
      ))}
    </select>
  );
}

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
  // The CRM's own fields. Null when they cannot be listed, and then a name is typed.
  const [fields, setFields] = useState();
  const [count, setCount] = useState(0);
  const [said, setSaid] = useState("");
  const label = CRMS[provider];
  const { place, help } = PLACES[provider];
  const verdicts = table.columns.filter((c) => c.value_type === "bool");
  const filter = table.columns.find((c) => c.name === only);
  const rows = table.rows.filter(
    (row) => !filter || row.values[filter.id] === true,
  ).length;

  const usable =
    !!saved?.includes(provider) &&
    (!needsId(provider) || cameFrom(table, provider));

  useEffect(() => {
    setFields(undefined);
    if (!usable) return;
    let gone = false;
    api(`/v1/integrations/${provider}/fields`).then(
      (found) => gone || setFields(found),
      () => gone || setFields(null),
    );
    return () => {
      gone = true;
    };
  }, [provider, usable]);

  function send(e) {
    e.preventDefault();
    act(async () => {
      setSaid("");
      const body = buildPush(provider, { chosen, places, only, site }, fields);
      const does = needsId(provider)
        ? "Companies that are no longer there are skipped."
        : "Companies that are not there yet are added.";
      if (
        !confirm(
          `Send ${chosen.map(heading).join(", ")} for up to ${rows.toLocaleString("en-US")} ${rows === 1 ? "row" : "rows"} to ${label}? This replaces what is there now. ${does}`,
        )
      )
        return;
      const path = `/v1/tables/${tableId}/push/${provider}`;
      try {
        setSaid(pushed(provider, await pushAll(api, path, body, setCount)));
      } finally {
        setCount(0);
      }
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
  else if (fields === undefined)
    form = <p className={outreach.empty}>Reading the {place} list…</p>;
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
                    <Place
                      label={`${label} ${place} for ${heading(name)}`}
                      fields={fields}
                      fresh={provider === "hubspot" && suggest(provider, name)}
                      value={places[name] ?? placeFor(provider, name, fields)}
                      choose={(to) => setPlaces({ ...places, [name]: to })}
                    />
                  )}
                </li>
              );
            })}
          </ul>
        </fieldset>
        {!fields && <small>{help}</small>}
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
        {!!count && (
          <p role="status">{count.toLocaleString("en-US")} sent so far.</p>
        )}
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
