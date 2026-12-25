import { useState } from "react";
import { day } from "../lib/customers";
import { call } from "../session";
import styles from "./customers.module.css";

/** People who asked on the website. Approving needs a name for their workspace. */
export default function Requests({ requests, busy, act, send }) {
  if (!requests.length) return null;
  return (
    <section className={styles.requests}>
      <h3>Waiting for an answer</h3>
      <ul className={styles.list}>
        {requests.map((r) => (
          <Request key={r.email} {...{ r, busy, act, send }} />
        ))}
      </ul>
    </section>
  );
}

function Request({ r, busy, act, send }) {
  const [company, setCompany] = useState("");
  return (
    <li>
      <div>
        <strong>{r.email}</strong>
        {r.wants && <span>“{r.wants}”</span>}
        <span>Asked {day(r.asked_at)}</span>
      </div>
      <form
        className={styles.answer}
        onSubmit={(e) => {
          e.preventDefault();
          act(
            () => send({ company, email: r.email }),
            `Invitation sent to ${r.email}.`,
          );
        }}
      >
        <input
          required
          maxLength={120}
          placeholder="Company name"
          aria-label={"Company name for " + r.email}
          value={company}
          onChange={(e) => setCompany(e.target.value)}
        />
        <button aria-label={"Approve " + r.email} disabled={busy}>
          Approve
        </button>
        <button
          type="button"
          className={styles.decline}
          aria-label={"Decline " + r.email}
          disabled={busy}
          onClick={() => {
            if (
              confirm(
                `Decline ${r.email}? This deletes the request. They are not told.`,
              )
            )
              act(
                () => call("/invite-requests/decline", { email: r.email }),
                `Request from ${r.email} deleted.`,
              );
          }}
        >
          Decline
        </button>
      </form>
    </li>
  );
}
