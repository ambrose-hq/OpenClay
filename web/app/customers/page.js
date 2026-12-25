"use client";
import { useEffect, useState } from "react";
import Logo from "../components/Logo";
import { standing } from "../lib/customers";
import { call, signedOut } from "../session";
import Requests from "./Requests";
import styles from "./customers.module.css";

// Only for the people who run the server. The API refuses everyone else.
export default function Customers() {
  const [customers, setCustomers] = useState(null);
  const [requests, setRequests] = useState([]);
  const [company, setCompany] = useState("");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState("");
  const [error, setError] = useState("");

  async function load() {
    const [asks, invited] = await Promise.all([
      call("/invite-requests?limit=500"),
      call("/customers?limit=500"),
    ]);
    setRequests(asks);
    setCustomers(invited);
  }
  useEffect(() => {
    load().catch((e) => {
      if (signedOut(e)) window.location.replace("/sign-in");
      else setError(e.message);
    });
  }, []);

  async function act(fn, done) {
    setBusy(true);
    setSaid("");
    setError("");
    try {
      await fn();
      await load();
      setSaid(done);
    } catch (e) {
      setError(e.message);
    }
    setBusy(false);
  }
  const send = (who) => call("/customers", who);

  return (
    <main>
      <header className="top">
        <div className="bar">
          <h1 className="brand">
            <Logo />
            Open Prospect
          </h1>
          <a className={styles.back} href="/">
            Back to your tables
          </a>
        </div>
      </header>
      <div className={styles.page}>
        <h2>Invite customers</h2>
        {customers && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              act(async () => {
                await send({ company, email });
                setCompany("");
                setEmail("");
              }, `Invitation sent to ${email}.`);
            }}
          >
            <p>
              Invite one person from each company. They get an email with a
              link, and their workspace is ready when they sign in. They can
              then invite their own teammates.
            </p>
            <label>
              Company name
              <input
                required
                maxLength={120}
                value={company}
                onChange={(e) => setCompany(e.target.value)}
              />
            </label>
            <label>
              Their work email
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </label>
            <button disabled={busy}>Send invitation</button>
          </form>
        )}
        <p role="status" className={styles.said}>
          {said}
        </p>
        {error && (
          <p role="alert" className={styles.said}>
            {error}
          </p>
        )}
        <Requests {...{ requests, busy, act, send }} />
        {customers &&
          (customers.length ? (
            <ul className={styles.list}>
              {customers.map((c) => (
                <li key={c.email}>
                  <div>
                    <strong>{c.company}</strong>
                    <span>{c.email}</span>
                  </div>
                  <span>{standing(c)}</span>
                  {!c.joined_at && (
                    <div className={styles.actions}>
                      <button
                        aria-label={
                          "Send the invitation to " + c.email + " again"
                        }
                        disabled={busy}
                        onClick={() =>
                          act(
                            () => send({ company: c.company, email: c.email }),
                            `Invitation sent to ${c.email} again.`,
                          )
                        }
                      >
                        Send again
                      </button>
                      <button
                        aria-label={"Cancel the invitation to " + c.email}
                        disabled={busy}
                        onClick={() => {
                          if (
                            confirm(
                              `Cancel the invitation to ${c.email}? Their link stops working.`,
                            )
                          )
                            act(
                              () =>
                                call("/customers/cancel", { email: c.email }),
                              `Invitation to ${c.email} cancelled.`,
                            );
                        }}
                      >
                        Cancel
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p>No company has been invited yet.</p>
          ))}
      </div>
    </main>
  );
}
