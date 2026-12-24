import { useEffect, useState } from "react";
import api from "../lib/api";
import { when } from "../lib/format";
import { chooseRows } from "../lib/outreach";
import styles from "./Outreach.module.css";

export default function Reports({ table, tableId, act }) {
  const base = "/v1/tables/" + tableId + "/reports";
  const [reports, setReports] = useState([]);
  const [owner, setOwner] = useState(true);
  const [fresh, setFresh] = useState(null);
  const [copied, setCopied] = useState(false);
  const criteria = table.columns.filter(
    (c) => c.kind === "reasoning" && c.value_type === "bool",
  );
  async function load() {
    try {
      setReports(await api(base));
    } catch (error) {
      if (error.message !== "Owner session required") throw error;
      setOwner(false);
    }
  }
  useEffect(() => {
    act(load);
  }, []);
  const qualify = (c) => chooseRows(table, "yes:" + c.id).length;
  return (
    <section>
      <h2>Client reports</h2>
      {!owner && (
        <p className={styles.empty}>
          Only a signed-in workspace owner can share a report.
        </p>
      )}
      {owner && !criteria.length && (
        <p className={styles.empty}>
          Add a yes or no rule first, such as fit. The report lists the
          companies where it is yes.
        </p>
      )}
      {owner && criteria.length > 0 && (
        <form
          className={styles.form}
          onSubmit={(e) => {
            e.preventDefault();
            const { column_id, domain_field, days } = Object.fromEntries(
              new FormData(e.currentTarget),
            );
            act(async () => {
              const made = await api(base, {
                column_id: Number(column_id),
                domain_field,
                expires_in_hours: Number(days) * 24,
              });
              setFresh({ ...made, link: location.origin + made.link });
              setCopied(false);
              await load();
            });
          }}
        >
          <p>
            Share a read-only page of the companies that qualify, with the
            reason and sources. It shows today’s answers and doesn’t change
            later.
          </p>
          <label>
            Companies where this is yes
            <select name="column_id">
              {criteria.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} ({qualify(c).toLocaleString()})
                </option>
              ))}
            </select>
          </label>
          <label>
            Website field
            <select
              name="domain_field"
              defaultValue={table.fields.find((f) => /domain|site/i.test(f))}
            >
              {table.fields.map((f) => (
                <option key={f}>{f}</option>
              ))}
            </select>
          </label>
          <label>
            Link works for
            <select name="days" defaultValue="7">
              <option value="1">1 day</option>
              <option value="7">7 days</option>
              <option value="30">30 days</option>
            </select>
          </label>
          <button>Create link</button>
        </form>
      )}
      {fresh && (
        <div className="notice" role="status">
          <span>
            A report with {fresh.count}{" "}
            {fresh.count === 1 ? "company" : "companies"} is ready.{" "}
            {fresh.left_out > 0 &&
              `${fresh.left_out} left out, because the proof is weak. `}
            Copy the
            link now, because it isn’t shown again. Anyone who has it can read
            the report.
          </span>
          <input
            readOnly
            aria-label="Report link"
            className={styles.link}
            value={fresh.link}
            onFocus={(e) => e.target.select()}
          />
          <span className={styles.actions}>
            <button
              onClick={() =>
                act(async () => {
                  await navigator.clipboard.writeText(fresh.link);
                  setCopied(true);
                })
              }
            >
              {copied ? "Copied" : "Copy link"}
            </button>
            <a
              className="button"
              href={fresh.link}
              target="_blank"
              rel="noopener"
            >
              Open report
            </a>
          </span>
        </div>
      )}
      {reports.length > 0 && (
        <div className={styles.block}>
          <h3>Shared reports</h3>
          <ul className={styles.rows}>
            {reports.map((r) => {
              const over = new Date(r.expires_at) < new Date();
              return (
                <li key={r.id}>
                  <span>Report {r.id}</span>
                  <small>
                    {over ? "Expired" : "Works until"}{" "}
                    {when(r.expires_at)}
                  </small>
                  <button
                    aria-label={"Delete report " + r.id}
                    onClick={() =>
                      confirm("Delete this report? Its link stops working.") &&
                      act(async () => {
                        await api(base + "/" + r.id, null, "DELETE");
                        if (fresh?.id === r.id) setFresh(null);
                        await load();
                      })
                    }
                  >
                    Delete
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </section>
  );
}
