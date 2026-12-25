import { useEffect, useState } from "react";
import api from "../lib/api";
import styles from "./Outreach.module.css";

const GMAIL = { host: "smtp.gmail.com", port: 465 };

export default function Mailbox({ act, mailbox, changed }) {
  const [gmail, setGmail] = useState(!mailbox || mailbox.host === GMAIL.host);
  const [message, setMessage] = useState("");
  const say = (fn, done) => {
    setMessage("");
    act(async () => {
      setMessage((await fn()) || done);
    });
  };
  return (
    <div className={mailbox ? undefined : styles.split}>
      <form
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          const { password, provider, ...rest } = Object.fromEntries(
            new FormData(form),
          );
          say(async () => {
            await api(
              "/v1/mailbox",
              {
                ...rest,
                imap_host: rest.imap_host || null,
                ...(gmail && { ...GMAIL, username: rest.from_address }),
                port: gmail ? GMAIL.port : Number(rest.port),
                daily_limit: Number(rest.daily_limit),
                ...(password && { password }),
              },
              "PUT",
            );
            form.elements.password.value = "";
            await changed();
          }, "Saved. Send yourself a test email to check it.");
        }}
      >
        <p>
          {mailbox
            ? "Emails go out from this mailbox."
            : "Connect your own mailbox to email the companies in your lists. You see and approve every email first."}
        </p>
        <fieldset className={styles.choice}>
          <legend>Mailbox</legend>
          {[
            [true, "Gmail or Google Workspace"],
            [false, "Another mail server"],
          ].map(([value, label]) => (
            <label key={label}>
              <input
                type="radio"
                name="provider"
                checked={gmail === value}
                onChange={() => setGmail(value)}
              />
              {label}
            </label>
          ))}
        </fieldset>
        <label>
          Your name
          <input
            name="from_name"
            required
            maxLength={100}
            autoComplete="name"
            defaultValue={mailbox?.from_name}
          />
        </label>
        <label>
          Email address
          <input
            type="email"
            name="from_address"
            required
            defaultValue={mailbox?.from_address}
          />
        </label>
        {!gmail && (
          <>
            <label>
              Mail server
              <input
                name="host"
                required
                placeholder="smtp.example.com"
                defaultValue={mailbox?.host}
              />
            </label>
            <label>
              Port
              <select name="port" defaultValue={mailbox?.port ?? 465}>
                <option>465</option>
                <option>587</option>
              </select>
            </label>
            <label>
              Username
              <input
                name="username"
                required
                autoComplete="off"
                defaultValue={mailbox?.username}
              />
            </label>
            <label>
              Incoming mail server, for follow-ups
              <input
                name="imap_host"
                placeholder="imap.example.com"
                defaultValue={mailbox?.imap_host}
              />
              <small>
                Follow-up emails need it, to stop when someone replies. It uses
                the same username and password.
              </small>
            </label>
          </>
        )}
        <label>
          {gmail ? "App password" : "Password"}
          <input
            type="password"
            name="password"
            required={!mailbox}
            autoComplete="new-password"
            placeholder={mailbox ? "Saved. Enter one to replace it" : ""}
          />
        </label>
        {gmail && (
          <p>
            Use an app password, not your usual password.{" "}
            <a
              href="https://myaccount.google.com/apppasswords"
              target="_blank"
              rel="noopener noreferrer"
            >
              Create one in your Google account
            </a>
            . It needs 2-step verification.
          </p>
        )}
        <label>
          Postal address
          <textarea
            name="postal_address"
            rows={2}
            required
            maxLength={500}
            defaultValue={mailbox?.postal_address}
          />
          <small>
            Shown at the end of every email, next to the unsubscribe link. Many
            countries require it.
          </small>
        </label>
        <label>
          Most emails a day
          <input
            type="number"
            name="daily_limit"
            min="1"
            max="200"
            required
            defaultValue={mailbox?.daily_limit ?? 40}
          />
          <small>Sending slowly keeps you out of spam folders.</small>
        </label>
        <button>{mailbox ? "Save changes" : "Connect mailbox"}</button>
      </form>
      {mailbox && (
        <div className={styles.actions}>
          <button
            onClick={() =>
              say(
                async () =>
                  (await api("/v1/mailbox/test", undefined, "POST"))
                    .test_mode && "Test mode is on, so nothing was sent.",
                "Test sent to " + mailbox.from_address + ".",
              )
            }
          >
            Send me a test email
          </button>
          <button
            onClick={() =>
              confirm(
                "Disconnect this mailbox? Emails still waiting are cancelled.",
              ) &&
              act(async () => {
                await api("/v1/mailbox", null, "DELETE");
                await changed();
              })
            }
          >
            Disconnect
          </button>
          {message && <span role="status">{message}</span>}
        </div>
      )}
      {mailbox && <OptOuts act={act} />}
      {!mailbox && (
        <div>
          <h3>How sending works</h3>
          <ol className={styles.steps}>
            <li>
              <b>Connect your mailbox.</b> Emails go out from your own address,
              and replies come back to it.
            </li>
            <li>
              <b>Write one email.</b> Add details from the table, such as the
              company name, and follow-ups if you want them.
            </li>
            <li>
              <b>Read each one, then approve.</b> Nothing is sent before that.
              Follow-ups stop when someone replies or unsubscribes.
            </li>
          </ol>
        </div>
      )}
    </div>
  );
}

function OptOuts({ act }) {
  const [people, setPeople] = useState([]);
  const load = async () => setPeople(await api("/v1/opt-outs?limit=500"));
  useEffect(() => {
    act(load);
  }, []);
  return (
    <div className={styles.block}>
      <h3>Never email</h3>
      <p className={styles.hint}>
        People who unsubscribe are added here. It covers every table.
      </p>
      <form
        className={styles.add}
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          act(async () => {
            await api("/v1/opt-outs", {
              email: new FormData(form).get("email"),
            });
            form.reset();
            await load();
          });
        }}
      >
        <label>
          Email address
          <input type="email" name="email" required />
        </label>
        <button>Add</button>
      </form>
      <ul className={styles.rows}>
        {people.map((p) => (
          <li key={p.id}>
            <span>{p.address}</span>
            <small>
              {p.source === "unsubscribed" ? "Unsubscribed" : "Added"}{" "}
              {new Date(p.created_at).toLocaleDateString()}
            </small>
            <button
              aria-label={"Remove " + p.address}
              onClick={() =>
                confirm(
                  p.source === "unsubscribed"
                    ? `${p.address} asked not to get your emails. Remove them from this list only if they asked you to.`
                    : `Allow emails to ${p.address} again?`,
                ) &&
                act(async () => {
                  await api("/v1/opt-outs/" + p.id, null, "DELETE");
                  await load();
                })
              }
            >
              Remove
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
