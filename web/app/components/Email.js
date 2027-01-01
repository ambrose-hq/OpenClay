import { useEffect, useId, useRef, useState } from "react";
import api from "../lib/api";
import {
  byReason,
  chooseRows,
  contactColumns,
  days,
  outdatedEmails,
  outdatedNotice,
  pace,
  previewOf,
  sameAddress,
  weakEmails,
  weakNotice,
  yesNoColumns,
} from "../lib/outreach";
import Mailboxes, { Mailbox } from "./Mailbox";
import styles from "./Outreach.module.css";
import Results from "./Results";
import Sent from "./Sent";

const MOST = 500;
const MOST_FOLLOW_UPS = 4;

export default function Email({ table, tableId, act }) {
  // undefined while loading
  const [mailboxes, setMailboxes] = useState();
  const [owner, setOwner] = useState(true);
  const [view, setView] = useState("Write");
  async function load() {
    try {
      setMailboxes(await api("/v1/mailboxes"));
    } catch (error) {
      if (error.message !== "Owner session required") throw error;
      setOwner(false);
      setMailboxes([]);
    }
  }
  useEffect(() => {
    act(load);
  }, []);
  if (mailboxes === undefined) return null;
  const connect = owner && !mailboxes.length;
  const paused = mailboxes.filter((m) => m.error);
  return (
    <section>
      <h2>Email</h2>
      {connect ? (
        <Mailbox act={act} changed={load} />
      ) : (
        <>
          <div className={styles.views} role="group" aria-label="Email">
            {["Write", "Results", "Sent", ...(owner ? ["Mailboxes"] : [])].map(
              (name) => (
                <button
                  key={name}
                  aria-pressed={name === view}
                  onClick={() => setView(name)}
                >
                  {name}
                </button>
              ),
            )}
          </div>
          {paused.length > 0 && view !== "Mailboxes" && (
            <div className="notice">
              {paused.length === mailboxes.length
                ? "Sending is paused. "
                : `Sending from ${paused[0].from_address} is paused. `}
              {paused[0].error}
              <button onClick={() => setView("Mailboxes")}>
                Check mailboxes
              </button>
            </div>
          )}
          {view === "Write" && (
            <Write
              table={table}
              tableId={tableId}
              act={act}
              mailboxes={mailboxes}
              sent={() => setView("Sent")}
            />
          )}
          {view === "Results" && <Results tableId={tableId} act={act} />}
          {view === "Sent" && (
            <Sent table={table} tableId={tableId} act={act} />
          )}
          {view === "Mailboxes" && (
            <Mailboxes act={act} mailboxes={mailboxes} changed={load} />
          )}
        </>
      )}
    </section>
  );
}

function Write({ table, tableId, act, mailboxes, sent }) {
  const base = "/v1/tables/" + tableId + "/emails";
  const saved = "email:" + tableId;
  const people = contactColumns(table);
  const fields = table.fields.filter((f) => /mail/i.test(f));
  const recipients = [
    ...people.map((c) => ["column:" + c.id, `First person in “${c.name}”`]),
    ...[...fields, ...table.fields.filter((f) => !fields.includes(f))].map(
      (f) => ["field:" + f, `Address in “${f}”`],
    ),
  ];
  const [draft, setDraft] = useState(() => {
    const empty = {
      to: recipients[0][0],
      rows: "all",
      left: [],
      subject: "",
      body: "",
      second: null,
      later: [],
      // Mailboxes not to use for this email.
      without: [],
    };
    // Keep an unsent email when someone looks at another page.
    const kept = JSON.parse(sessionStorage.getItem(saved) || "null");
    return kept && recipients.some(([value]) => value === kept.to)
      ? { ...empty, ...kept }
      : empty;
  });
  const [preview, setPreview] = useState(null);
  const [at, setAt] = useState(0);
  // The message box used last, where a detail is added: -1 is the first email, and
  // -2 its second version.
  const writing = useRef(-1);
  const boxes = useRef({});
  const beside = useRef();
  // Whether the next preview comes from "Preview emails".
  const asked = useRef(false);
  function change(part) {
    const next = { ...draft, ...part };
    setDraft(next);
    setPreview(null);
    sessionStorage.setItem(saved, JSON.stringify(next));
  }
  useEffect(() => {
    // Leaving someone out must not move the page.
    if (!preview || !asked.current) return;
    asked.current = false;
    // On a phone the preview is below the form. Beside a long form its notices can
    // be above the window.
    const notices = [...beside.current.querySelectorAll(".notice")];
    const hidden = notices.length
      ? notices.some((notice) => {
          const { top, bottom } = notice.getBoundingClientRect();
          return top < 0 || bottom > innerHeight;
        })
      : beside.current.getBoundingClientRect().top > innerHeight / 2;
    if (hidden) beside.current.scrollIntoView();
  }, [preview]);
  // Rows someone left out stay out until they put them back.
  const left = chooseRows(table, draft.rows).filter((id) =>
    draft.left.includes(id),
  );
  const choices = [
    ["all", "Every row"],
    ...yesNoColumns(table).flatMap((c) => [
      ["yes:" + c.id, `Where ${c.name} is yes`],
      ...(chooseRows(table, "weak:" + c.id).length
        ? [["weak:" + c.id, `Where ${c.name} is yes, but the proof is weak`]]
        : []),
    ]),
    ...[...new Set(table.rows.flatMap((row) => row.tags))].map((tag) => [
      "tag:" + tag,
      `Segment ${tag}`,
    ]),
  ];
  const rows = chooseRows(table, draft.rows);
  const fromPeople = draft.to.startsWith("column:");
  const details = [
    ...(fromPeople
      ? ["contact.first_name", "contact.name", "contact.title"]
      : []),
    ...table.fields,
    ...table.columns.filter((c) => !people.includes(c)).map((c) => c.name),
  ];
  const using = mailboxes.filter((m) => !draft.without.includes(m.id));
  // A paused one is passed over while another works.
  const working = using.filter((m) => !m.error);
  const senders = working.length ? working : using;
  const limit = senders.reduce((sum, m) => sum + m.daily_limit, 0);
  const request = (without) => ({
    ...(fromPeople
      ? { recipient_column_id: Number(draft.to.slice(7)) }
      : { recipient_field: draft.to.slice(6) }),
    subject: draft.subject,
    body: draft.body,
    ...(draft.second && { second: draft.second }),
    ...(using.length < mailboxes.length && {
      mailbox_ids: using.map((m) => m.id),
    }),
    follow_ups: draft.later.map(({ wait_days, body }) => ({
      wait_days: Number(wait_days),
      body,
    })),
    row_ids: chooseRows(table, draft.rows, without),
  });
  function show(without, start = 0) {
    act(async () => {
      const result = await previewOf(
        api,
        base + "/preview",
        request(without),
      ).catch((error) => {
        // The old preview still has whoever was just left out, so it goes too.
        change({ left: without });
        if (error.message !== "Connect a mailbox first") throw error;
        throw new Error("Ask a workspace owner to connect a mailbox first.");
      });
      change({ left: without });
      setPreview(result);
      setAt(Math.min(start, Math.max(0, result.emails.length - 1)));
    });
  }
  const leaveOut = (emails, start) =>
    show([...draft.left, ...sameAddress(table, draft.to, ...emails)], start);
  const changeLater = (i, part) =>
    change({
      later: draft.later.map((f, n) => (n === i ? { ...f, ...part } : f)),
    });
  function insert(name) {
    const last = writing.current;
    const i = (last === -2 ? draft.second : draft.later[last]) ? last : -1;
    const box = boxes.current[i];
    const { selectionStart: start, selectionEnd: end, value } = box;
    const added = `{{${name}}}`;
    const body = value.slice(0, start) + added + value.slice(end);
    if (i === -1) change({ body });
    else if (i === -2) change({ second: { ...draft.second, body } });
    else changeLater(i, { body });
    requestAnimationFrame(() => {
      box.focus();
      box.setSelectionRange(start + added.length, start + added.length);
    });
  }
  const message = (i) => ({
    ref: (box) => {
      boxes.current[i] = box;
    },
    onFocus: () => {
      writing.current = i;
    },
    required: true,
    maxLength: 20000,
  });
  const nameOf = (id) => {
    const row = table.rows.find((r) => r.id === id);
    return row?.inputs[table.fields[0]] || "Row " + id;
  };
  const letter = preview?.emails[at];
  const count = preview?.emails.length;
  const old = preview ? outdatedEmails(table, draft.rows, preview.emails) : [];
  const oldHere = old.find((email) => email.row_id === letter?.row_id);
  const weak = preview ? weakEmails(preview.emails) : [];
  return (
    <div className={styles.split}>
      <form
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
          asked.current = true;
          show(draft.left);
        }}
      >
        <label>
          Send to
          <select
            value={draft.to}
            onChange={(e) => change({ to: e.target.value })}
          >
            {recipients.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          Rows
          <select
            value={draft.rows}
            onChange={(e) => change({ rows: e.target.value })}
          >
            {choices.map(([value, label]) => (
              <option key={value} value={value}>
                {label} ({chooseRows(table, value).length.toLocaleString()})
              </option>
            ))}
          </select>
        </label>
        {mailboxes.length > 1 && (
          <fieldset className={styles.choice}>
            <legend>Send from</legend>
            {mailboxes.map((m) => (
              <label key={m.id}>
                <input
                  type="checkbox"
                  checked={using.includes(m)}
                  // At least one is needed.
                  disabled={using.length === 1 && using.includes(m)}
                  onChange={(e) =>
                    change({
                      without: e.target.checked
                        ? draft.without.filter((id) => id !== m.id)
                        : [...draft.without, m.id],
                    })
                  }
                />
                {m.from_address}
              </label>
            ))}
          </fieldset>
        )}
        <label>
          {draft.second ? "Subject, version A" : "Subject"}
          <input
            required
            maxLength={300}
            value={draft.subject}
            onChange={(e) => change({ subject: e.target.value })}
          />
        </label>
        <label>
          {draft.second ? "Message, version A" : "Message"}
          <textarea
            {...message(-1)}
            rows={draft.second ? 7 : 11}
            value={draft.body}
            onChange={(e) => change({ body: e.target.value })}
          />
        </label>
        {draft.second ? (
          <fieldset className={styles.later}>
            <legend>Version B</legend>
            <p>Half the people get this one. Nobody gets both.</p>
            <button type="button" onClick={() => change({ second: null })}>
              Remove
            </button>
            <label>
              Subject
              <input
                required
                maxLength={300}
                value={draft.second.subject}
                onChange={(e) =>
                  change({
                    second: { ...draft.second, subject: e.target.value },
                  })
                }
              />
            </label>
            <label>
              Message
              <textarea
                {...message(-2)}
                rows={7}
                value={draft.second.body}
                onChange={(e) =>
                  change({ second: { ...draft.second, body: e.target.value } })
                }
              />
            </label>
          </fieldset>
        ) : (
          <div className={styles.actions}>
            <button
              type="button"
              onClick={() =>
                change({
                  second: { subject: draft.subject, body: draft.body },
                })
              }
            >
              Try a second version
            </button>
            <span>See which one gets more replies.</span>
          </div>
        )}
        {draft.later.map((f, i) => (
          <fieldset key={i} className={styles.later}>
            <legend>Follow-up {i + 1}</legend>
            <label>
              Days to wait
              <input
                type="number"
                required
                min="1"
                max="60"
                value={f.wait_days}
                onChange={(e) => changeLater(i, { wait_days: e.target.value })}
              />
            </label>
            <button
              type="button"
              onClick={() =>
                change({ later: draft.later.filter((_, n) => n !== i) })
              }
            >
              Remove
            </button>
            <label>
              Message
              <textarea
                {...message(i)}
                rows={5}
                value={f.body}
                onChange={(e) => changeLater(i, { body: e.target.value })}
              />
            </label>
          </fieldset>
        ))}
        {draft.later.length < MOST_FOLLOW_UPS && (
          <div className={styles.actions}>
            <button
              type="button"
              onClick={() =>
                change({ later: [...draft.later, { wait_days: 3, body: "" }] })
              }
            >
              Add a follow-up
            </button>
            {!draft.later.length && <span>Stops when someone replies.</span>}
          </div>
        )}
        <div className={styles.details} role="group" aria-label="Add a detail">
          <span>Add a detail from the table</span>
          {details.map((name) => (
            <button type="button" key={name} onClick={() => insert(name)}>
              {name}
            </button>
          ))}
        </div>
        {rows.length > MOST && (
          <p>
            You can send to {MOST} rows at a time. Choose a smaller group first.
          </p>
        )}
        <button disabled={!rows.length || rows.length > MOST}>
          Preview emails
        </button>
      </form>
      <div ref={beside} className={styles.preview} aria-live="polite">
        {!preview && (
          <p className={styles.empty}>
            Every email appears here before anything is sent.
          </p>
        )}
        {old.length > 0 && (
          <Warning emails={old} leave={() => leaveOut(old)}>
            {outdatedNotice(old, count)}
          </Warning>
        )}
        {weak.length > 0 && (
          <Warning emails={weak} leave={() => leaveOut(weak)}>
            {weakNotice(weak, count)}
          </Warning>
        )}
        {letter && (
          <>
            <div className={styles.pager}>
              <h3>
                Email {at + 1} of {count}
                {letter.version && `, version ${letter.version}`}
              </h3>
              <button disabled={!at} onClick={() => setAt(at - 1)}>
                Previous
              </button>
              <button disabled={at + 1 >= count} onClick={() => setAt(at + 1)}>
                Next
              </button>
            </div>
            {oldHere && (
              <p className={styles.old}>
                Out of date: {oldHere.names.join(", ")}
              </p>
            )}
            {letter.weak.length > 0 && (
              <p className={styles.old}>Weak proof: {letter.weak.join(", ")}</p>
            )}
            <article className={styles.letter}>
              <dl>
                <dt>From</dt>
                <dd>
                  {letter.from_name} &lt;{letter.from_address}&gt;
                </dd>
                <dt>To</dt>
                <dd>{letter.to}</dd>
                <dt>Subject</dt>
                <dd>
                  <strong>{letter.subject}</strong>
                </dd>
              </dl>
              <p>{letter.body}</p>
              {letter.follow_ups.map((f, i) => (
                <div key={i}>
                  <h4>{days(f.wait_days)} later, if they haven’t replied</h4>
                  <p>{f.body}</p>
                </div>
              ))}
            </article>
            <button onClick={() => leaveOut([letter], at)}>
              Leave out {nameOf(letter.row_id)}
            </button>
          </>
        )}
        {preview && !count && (
          <p className={styles.empty}>
            {left.length
              ? "Nobody is left to email, so there is nothing to send."
              : "There is nobody to email in these rows."}
          </p>
        )}
        {preview && (left.length > 0 || preview.skipped.length > 0) && (
          <div className={styles.skipped}>
            <h3>Not getting this email</h3>
            {left.length > 0 && (
              <Reason
                title="You left them out"
                names={left.map(nameOf)}
                // With nobody left, this is the way back.
                open={!count}
              >
                <button onClick={() => show([])}>Put them back</button>
              </Reason>
            )}
            {byReason(preview.skipped).map(([reason, group]) => (
              <Reason
                key={reason}
                title={reason}
                names={group.map((s) => nameOf(s.row_id))}
              />
            ))}
          </div>
        )}
        {preview && !count && left.length > 0 && (
          <button disabled>Approve and send</button>
        )}
        {count > 0 && (
          <div className={styles.approve}>
            <button
              className="primary"
              onClick={() =>
                act(async () => {
                  await api(base, {
                    ...request(draft.left),
                    approval: preview.approval,
                  });
                  sessionStorage.removeItem(saved);
                  sent();
                })
              }
            >
              Approve and send {count} {count === 1 ? "email" : "emails"}
              {draft.later.length > 0 && " with follow-ups"}
            </button>
            <p>
              {preview.test_mode
                ? "Test mode is on, so nothing really goes out."
                : (senders.length > 1
                    ? "Each mailbox sends one a minute"
                    : "One goes out each minute") +
                  (limit
                    ? `, up to ${limit} a day${senders.length > 1 ? " together" : ""}. This takes ${pace(count, limit, senders.length)}.`
                    : ".") +
                  " You can cancel the ones still waiting."}
              {draft.later.length > 0 &&
                " Follow-ups go out later, in the same conversation. They stop when someone replies or unsubscribes."}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}

/** Says what to check in some of the emails, or leaves those people out. */
function Warning({ emails, leave, children }) {
  const id = useId();
  return (
    <div className="notice" role="status">
      <span id={id}>{children}</span>
      <button aria-describedby={id} onClick={leave}>
        Leave {emails.length === 1 ? "that person" : "them"} out
      </button>
    </div>
  );
}

function Reason({ title, names, open, children }) {
  return (
    <details open={open}>
      <summary>
        {title} <span>{names.length.toLocaleString()}</span>
      </summary>
      <p>{names.join(", ")}</p>
      {children}
    </details>
  );
}
