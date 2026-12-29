import { useEffect, useRef, useState } from "react";
import api from "../lib/api";
import { cameFrom, CRMS, importAll } from "../lib/crm";
import { call, localMode } from "../session";

/** The connected CRMs. Undefined while loading, null for people who may not see them. */
export function useConnected(menu) {
  const [saved, setSaved] = useState();
  // Opening and closing the account menu may have changed the connections.
  useEffect(() => {
    if (menu) return;
    call("/integrations").then(
      (all) => setSaved(all.map((item) => item.provider)),
      // Only owners may see connections. For any other error, let the request say why.
      (e) => setSaved(e.status === 403 ? null : Object.keys(CRMS)),
    );
  }, [menu]);
  return saved;
}

/** Bring in companies from a CRM the owner has connected. It only reads the CRM. */
export default function CrmImport({ act, table, tableId, open, account }) {
  const saved = useConnected(account.menu);
  // Without sign-in there is no account menu, which is where a CRM is connected.
  const [local, setLocal] = useState(false);
  useEffect(() => {
    call("/me").catch((e) => setLocal(localMode(e)));
  }, []);
  const [provider, setProvider] = useState("hubspot");
  const [name, setName] = useState("");
  const [into, setInto] = useState("new");
  const [count, setCount] = useState(0);
  // How far an import that failed part of the way got.
  const progress = useRef({});
  const label = CRMS[provider];

  function choose(set) {
    return (e) => {
      set(e.target.value);
      progress.current = {};
      setCount(0);
    };
  }
  const refresh = cameFrom(table, provider) && into === "same";

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        act(async () => {
          const title = name.trim() || label + " companies";
          const report = await importAll(
            api,
            provider,
            progress.current,
            refresh ? { table_id: tableId } : { name: title },
            setCount,
          );
          progress.current = {};
          setCount(0);
          await open(report, refresh ? table.name : title);
        });
      }}
    >
      <h2>Bring in companies from your CRM</h2>
      <p>
        Copies each company’s name, website, industry, city, country and size.
        Nothing in your CRM changes.
      </p>
      <label>
        CRM
        <select value={provider} onChange={choose(setProvider)}>
          {Object.entries(CRMS).map(([value, text]) => (
            <option key={value} value={value}>
              {text}
            </option>
          ))}
        </select>
      </label>
      {saved === null ? (
        <p>Only a workspace owner can import from a CRM. Ask yours to do it.</p>
      ) : saved && !saved.includes(provider) ? (
        <>
          <p>
            {label} is not connected yet.
            {local &&
              " Connecting a CRM needs sign-in, which is off on this server. Whoever runs the server can turn it on."}
          </p>
          {!local && (
            <button type="button" className="primary" onClick={account.open}>
              Connect {label}
            </button>
          )}
        </>
      ) : (
        saved && (
          <>
            {cameFrom(table, provider) && (
              <label>
                Put them in
                <select value={into} onChange={choose(setInto)}>
                  <option value="new">A new table</option>
                  <option value="same">{table.name}, to update it</option>
                </select>
              </label>
            )}
            {!refresh && (
              <label>
                Table name
                <input
                  maxLength={120}
                  value={name}
                  placeholder={label + " companies"}
                  onChange={choose(setName)}
                />
              </label>
            )}
            {refresh && (
              <p>
                New companies are added and changed ones updated. Your research
                stays, and companies you removed from {label} stay too.
              </p>
            )}
            {!!count && (
              <p role="status">
                {count.toLocaleString("en-US")} companies so far.
              </p>
            )}
            <button>{refresh ? "Update the table" : "Import companies"}</button>
          </>
        )
      )}
    </form>
  );
}
