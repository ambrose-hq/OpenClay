import { useEffect, useState } from "react";
import api from "../lib/api";
import { describe, download } from "../lib/filters";
import { when } from "../lib/format";
import { sheetFormula } from "../lib/imports";
import CrmPush from "./CrmPush";
import filters from "./Filters.module.css";
import styles from "./Outreach.module.css";

/** The CSV file, of every row or of the rows that match the Grid's filters. */
function Download({
  table,
  tableId,
  query,
  view,
  matching,
  problem,
  retry,
  running,
}) {
  const filtered = query.filters.length > 0;
  const hidden = table.columns.some((c) => c.hidden);
  return (
    <>
      <p className={styles.empty}>
        The latest answer in every column{hidden && ", including hidden ones"}.
      </p>
      {filtered && (
        <p className={styles.empty + " " + filters.words} role="status">
          The Grid is filtered:{" "}
          {query.filters.map((f) => describe(f, table)).join(", and ")}.{" "}
          {problem ||
            (matching === 0
              ? "No rows match, so only the whole table can be downloaded."
              : matching === undefined
                ? "Finding the rows that match…"
                : "The file keeps the order shown there.")}
          {running &&
            matching > 0 &&
            " A run is changing answers, so the file can hold a few more or fewer rows."}
        </p>
      )}
      {!filtered && query.sort.length > 0 && (
        <p className={styles.empty}>
          The file keeps the order in which the rows were added, not the order
          on the Grid.
        </p>
      )}
      <div className={styles.actions}>
        {filtered && !problem && matching > 0 && (
          <a className="button" href={"/api" + download(tableId, query, view)}>
            {matching === 1
              ? "Download this row"
              : `Download these ${matching.toLocaleString("en-US")} rows`}
          </a>
        )}
        <a className="button" href={"/api/tables/" + tableId + "/export"}>
          {filtered ? "Download every row" : "Download CSV"}
        </a>
        {filtered && problem && <button onClick={retry}>Try again</button>}
      </div>
    </>
  );
}

export default function Export({ act, account, ...shown }) {
  const { table, tableId } = shown;
  const base = "/v1/tables/" + tableId + "/sheet-link";
  const [link, setLink] = useState({});
  const [owner, setOwner] = useState(true);
  const [fresh, setFresh] = useState("");
  const [copied, setCopied] = useState(false);
  async function load() {
    try {
      setLink(await api(base));
    } catch (error) {
      if (error.message !== "Owner session required") throw error;
      setOwner(false);
    }
  }
  useEffect(() => {
    act(load);
  }, []);
  const made = link.created_at;
  const ended = made && new Date(link.expires_at) <= new Date();
  const local = ["localhost", "127.0.0.1"].includes(location.hostname);
  return (
    <section className={styles.stack}>
      <h2>Export “{table.name}”</h2>
      <Download {...shown} />
      <CrmPush act={act} table={table} tableId={tableId} account={account} />
      <div className={styles.block + " " + styles.stack}>
        <h3>Google Sheets</h3>
        {!owner ? (
          <p className={styles.empty}>
            Only a signed-in workspace owner can keep a Google Sheet up to date.
          </p>
        ) : (
          <>
            <p className={styles.empty}>
              Keep a Google Sheet up to date with this table. Google checks for
              changes about once an hour. Changes you make in the sheet don’t
              come back here. The sheet always holds the whole table, also when
              the Grid is filtered.
            </p>
            {local && (
              <p className={styles.hint}>
                Google can’t reach Open Prospect while it runs only on this
                computer. The link works once it has a public web address.
              </p>
            )}
            {made && !fresh && (
              <p className={styles.hint}>
                {ended
                  ? `The live link ended on ${when(link.expires_at)}. Make a new one to update the sheet again.`
                  : `Live link made ${when(made)}. It works until ${when(link.expires_at)}.`}
              </p>
            )}
            {fresh && (
              <div className="notice" role="status">
                <span>
                  Paste this into cell A1 of an empty sheet. If Google asks,
                  allow access. Copy it now, because it isn’t shown again.
                  Anyone who can open that sheet can read this whole table,
                  including columns you add later. The link works for 90 days.
                </span>
                <input
                  readOnly
                  aria-label="Formula for Google Sheets"
                  className={styles.link}
                  value={fresh}
                  onFocus={(e) => e.target.select()}
                />
                <button
                  onClick={() =>
                    act(async () => {
                      await navigator.clipboard.writeText(fresh);
                      setCopied(true);
                    })
                  }
                >
                  {copied ? "Copied" : "Copy formula"}
                </button>
              </div>
            )}
            <div className={styles.actions}>
              <button
                onClick={() => {
                  if (
                    made &&
                    !ended &&
                    !confirm(
                      "Make a new link? Sheets that use the current one stop updating.",
                    )
                  )
                    return;
                  act(async () => {
                    const fresh = await api(base, {});
                    setFresh(sheetFormula(location.origin, fresh.link));
                    setCopied(false);
                    await load();
                  });
                }}
              >
                {made ? "Make a new link" : "Make a live link"}
              </button>
              {made && (
                <button
                  onClick={() => {
                    if (
                      confirm(
                        "Turn off the live link? Sheets that use it stop updating.",
                      )
                    )
                      act(async () => {
                        await api(base, undefined, "DELETE");
                        setFresh("");
                        await load();
                      });
                  }}
                >
                  Turn off
                </button>
              )}
            </div>
          </>
        )}
      </div>
    </section>
  );
}
