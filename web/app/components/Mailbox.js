import { useEffect, useState } from "react";
import api from "../lib/api";
import styles from "./Outreach.module.css";

const GMAIL = { host: "smtp.gmail.com", port: 465 };

/** Every connected mailbox, and the people never to email. */
export default function Mailboxes({ act, mailboxes, changed }) {
  // The id of the one being changed, or "new".
  const [open, setOpen] = useState(mailboxes.length === 1 && mailboxes[0].id);
  const [message, setMessage] = useState("");
  const say = (fn, done) => {
    setMessage("");
    act(async () => {
      setMessage((await fn()) || done);
    });
  };
  const most = mailboxes.reduce((sum, m) => sum + m.daily_limit, 0);
  return (
    <>
      <p className={styles.empty}>
        {mailboxes.length === 1
          ? "Emails go out from this mailbox. Connect another to share the sending between them."
          : `New emails are shared between these ${mailboxes.length} mailboxes, up to ${most} a day together.`}
      </p>
      <ul className={`${styles.rows} ${styles.boxes}`}>
        {mailboxes.map((m) => (
          <li key={m.id}>
            <span>
              <strong>{m.from_address}</strong>
              <small>
                {m.error
                  ? "Paused. " + m.error
                  : `Up to ${m.daily_limit} a day`}
                {!m.imap_host && ". Can’t see replies"}
              </small>
            </span>
            <button
              onClick={() =>
                say(
                  async () => {
                    const url = "/v1/mailboxes/" + m.id + "/test";
                    const { test_mode } = await api(url, undefined, "POST");
                    await changed();
                    return test_mode && "Test mode is on, so nothing was sent.";
                  },
                  "Test sent to " + m.from_address + ".",
                )
              }
            >
              Send a test
            </button>
            <button
              aria-expanded={open === m.id}
              onClick={() => setOpen(open === m.id ? null : m.id)}
            >
              Change
            </button>
            <button
              onClick={() =>
                confirm(
                  `Disconnect ${m.from_address}? Emails still waiting to go out from it are cancelled.` +
                    (m.imap_host
                      ? " Replies to emails already sent are no longer checked, so add anyone who asks you to stop to “Never email” yourself."
                      : ""),
                ) &&
                act(async () => {
                  await api("/v1/mailboxes/" + m.id, null, "DELETE");
                  setOpen(null);
                  await changed();
                })
              }
            >
              Disconnect
            </button>
          </li>
        ))}
      </ul>
      <div className={styles.actions}>
        <button
          aria-expanded={open === "new"}
          onClick={() => setOpen(open === "new" ? null : "new")}
        >
          Connect another mailbox
        </button>
        {message && <span role="status">{message}</span>}
      </div>
      {open && (
        <Mailbox
          key={open}
          act={act}
          mailbox={mailboxes.find((m) => m.id === open)}
          another={open === "new" ? mailboxes[0] : null}
          changed={async (id) => {
            await changed();
            setOpen(id);
          }}
        />
      )}
      <OptOuts act={act} />
    </>
  );
}

/** The form for one mailbox. `another` is one to copy the sender's details from. */
export function Mailbox({ act, mailbox, another, changed }) {
  const known = mailbox || another;
  const [gmail, setGmail] = useState(!mailbox || mailbox.host === GMAIL.host);
  const [message, setMessage] = useState("");
  const say = (fn, done) => {
    setMessage("");
    act(async () => {
      setMessage((await fn()) || done);
    });
  };
  return (
    <div className={known ? undefined : styles.split}>
      <form
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          const { password, provider, ...rest } = Object.fromEntries(
            new FormData(form),
          );
          say(async () => {
            const saved = await api(
              "/v1/mailboxes" + (mailbox ? "/" + mailbox.id : ""),
              {
                ...rest,
                imap_host: rest.imap_host || null,
                ...(gmail && { ...GMAIL, username: rest.from_address }),
                port: gmail ? GMAIL.port : Number(rest.port),
                daily_limit: Number(rest.daily_limit),
                ...(password && { password }),
              },
              mailbox ? "PUT" : "POST",
            );
            form.elements.password.value = "";
            await changed(saved.id);
          }, "Saved. Send yourself a test email to check it.");
        }}
      >
        {known ? (
          <h3>{mailbox ? mailbox.from_address : "Another mailbox"}</h3>
        ) : (
          <p>
            Connect your own mailbox to email the companies in your lists. You
            see and approve every email first.
          </p>
        )}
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
            defaultValue={known?.from_name}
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
              Incoming mail server, for replies
              <input
                name="imap_host"
                placeholder="imap.example.com"
                defaultValue={mailbox?.imap_host}
              />
              <small>
                Shows who replied, and stops follow-ups when they do. It uses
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
            defaultValue={known?.postal_address}
          />
          <small>
            Shown at the end of every email, with how to opt out. Many countries
            require it.
          </small>
        </label>
        <fieldset className={styles.choice}>
          <legend>How people opt out</legend>
          {[
            ["link", "With an unsubscribe link"],
            ["reply", "By replying “stop”"],
          ].map(([value, label]) => (
            <label key={value}>
              <input
                type="radio"
                name="opt_out"
                value={value}
                defaultChecked={value === (known?.opt_out ?? "link")}
              />
              {label}
            </label>
          ))}
          <small>
            A short email with a link can land in spam more often. We look for
            replies every half hour, and add whoever says “stop” to Never email.
          </small>
        </fieldset>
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
          <small>Sending slowly helps you stay out of spam folders.</small>
        </label>
        <button>{mailbox ? "Save changes" : "Connect mailbox"}</button>
        {message && <p role="status">{message}</p>}
      </form>
      {!known && (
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
            <li>
              <b>See what came of it.</b> Results shows who replied, who bounced
              and who unsubscribed.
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
        People who unsubscribe or reply “stop” are added here. It covers every
        table.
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
