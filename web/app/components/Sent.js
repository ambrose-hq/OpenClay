import { useEffect, useState } from "react";
import api from "../lib/api";
import { when } from "../lib/format";
import { days } from "../lib/outreach";
import styles from "./Outreach.module.css";

const STATUS = {
  queued: "Waiting",
  sending: "Sending",
  sent: "Sent",
  unknown: "May have been sent",
  failed: "Not sent",
  cancelled: "Cancelled",
};
const MOST = 500;
const due = (email) =>
  email.next_attempt
    ? when(email.next_attempt)
    : `${days(email.wait_days)} after the one before`;
const status = (email) =>
  (email.unsubscribed_at && "Unsubscribed") ||
  (email.replied_at && "Replied") ||
  (email.bounced_at && "Bounced") ||
  (email.test_mode && email.status === "sent"
    ? "Test, not sent"
    : STATUS[email.status]);

export default function Sent({ table, tableId, act }) {
  const base = "/v1/tables/" + tableId + "/emails";
  const [emails, setEmails] = useState(null);
  const [blocked, setBlocked] = useState([]);
  async function load() {
    const [list, out] = await Promise.all([
      api(base + "?limit=" + MOST),
      api("/v1/opt-outs?limit=" + MOST),
    ]);
    setEmails(list);
    setBlocked(out.map((o) => o.address));
  }
  useEffect(() => {
    act(load);
  }, []);
  const waiting = emails?.filter((e) => e.status === "queued").length;
  useEffect(() => {
    if (!waiting) return;
    // One email goes out each minute.
    const timer = setInterval(() => load().catch(() => {}), 30000);
    return () => clearInterval(timer);
  }, [waiting]);
  if (!emails) return null;
  if (!emails.length)
    return <p className={styles.empty}>No emails from this table yet.</p>;
  const change = (path, body) =>
    act(async () => {
      await api(path, body);
      await load();
    });
  return (
    <>
      <div className={styles.summary}>
        <p>
          {[...Map.groupBy(emails, status)].map(([label, group]) => (
            <span key={label}>
              <strong>{group.length}</strong> {label.toLowerCase()}
            </span>
          ))}
        </p>
        {waiting > 0 && (
          <button
            onClick={() =>
              confirm("Cancel every email still waiting?") &&
              change(base + "/cancel", {})
            }
          >
            Cancel waiting emails
          </button>
        )}
      </div>
      {emails.length === MOST && (
        <p className={styles.hint}>Showing the latest {MOST}.</p>
      )}
      <ul className={styles.list}>
        {emails.map((e) => (
          <li key={e.id}>
            <details>
              <summary>
                <span>
                  <strong>{e.address}</strong>
                  {e.subject}
                  {e.step > 0 && <small>Follow-up {e.step}</small>}
                  {!e.step && e.version && <small>Version {e.version}</small>}
                </span>
                <span data-status={e.bounced_at ? "failed" : e.status}>
                  {status(e)}
                  <time>
                    {e.step > 0 && e.status === "queued"
                      ? due(e)
                      : when(e.attempted_at || e.created_at)}
                  </time>
                </span>
              </summary>
              {e.reason && <p className={styles.hint}>{e.reason}</p>}
              {e.from_address && (
                <p className={styles.hint}>From {e.from_address}</p>
              )}
              <p className={styles.body}>{e.body}</p>
              <div className={styles.actions}>
                {e.status === "queued" && (
                  <button
                    onClick={() =>
                      change(base + "/cancel", { email_ids: [e.id] })
                    }
                  >
                    {e.step > 0
                      ? "Cancel this and later follow-ups"
                      : "Cancel this email"}
                  </button>
                )}
                {blocked.includes(e.address) ? (
                  <span>Opted out of future emails</span>
                ) : (
                  <button
                    onClick={() =>
                      confirm(
                        `Never email ${e.address} again, from any table?`,
                      ) && change("/v1/opt-outs", { email: e.address })
                    }
                  >
                    Don’t email them again
                  </button>
                )}
              </div>
            </details>
          </li>
        ))}
      </ul>
    </>
  );
}
