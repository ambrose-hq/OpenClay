import { useEffect, useState } from "react";
import api from "../lib/api";
import { when } from "../lib/format";
import { sheetFormula } from "../lib/imports";
import styles from "./Outreach.module.css";

export default function Export({ table, tableId, act }) {
  const base = "/v1/tables/" + tableId + "/sheet-link";
  const [made, setMade] = useState(null);
  const [owner, setOwner] = useState(true);
  const [fresh, setFresh] = useState("");
  const [copied, setCopied] = useState(false);
  async function load() {
    try {
      setMade((await api(base)).created_at);
    } catch (error) {
      if (error.message !== "Owner session required") throw error;
      setOwner(false);
    }
  }
  useEffect(() => {
    act(load);
  }, []);
  const local = ["localhost", "127.0.0.1"].includes(location.hostname);
  return (
    <section className={styles.stack}>
      <h2>Export “{table.name}”</h2>
      <p className={styles.empty}>
        Every row, with every column’s latest answer.
      </p>
      <a className="button" href={"/api/tables/" + tableId + "/export"}>
        Download CSV
      </a>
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
              come back here.
            </p>
            {local && (
              <p className={styles.hint}>
                Google can’t reach Open Prospect while it runs only on this
                computer. The link works once it has a public web address.
              </p>
            )}
            {made && !fresh && (
              <p className={styles.hint}>Live link made {when(made)}.</p>
            )}
            {fresh && (
              <div className="notice" role="status">
                <span>
                  Paste this into cell A1 of an empty sheet. If Google asks,
                  allow access. Copy it now, because it isn’t shown again.
                  Anyone who can open that sheet can read this whole table,
                  including columns you add later.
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
                    !confirm(
                      "Make a new link? Sheets that use the current one stop updating.",
                    )
                  )
                    return;
                  act(async () => {
                    const { link } = await api(base, {});
                    setFresh(sheetFormula(location.origin, link));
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
