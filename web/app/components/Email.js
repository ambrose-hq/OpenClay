import { useEffect, useRef, useState } from "react";
import api from "../lib/api";
import {
  byReason,
  chooseRows,
  contactColumns,
  days,
  pace,
  yesNoColumns,
} from "../lib/outreach";
import Mailbox from "./Mailbox";
import styles from "./Outreach.module.css";
import Sent from "./Sent";

const MOST = 500;
const MOST_FOLLOW_UPS = 4;

export default function Email({ table, tableId, act }) {
  // undefined while loading, null when no mailbox is connected
  const [mailbox, setMailbox] = useState();
  const [owner, setOwner] = useState(true);
  const [view, setView] = useState("Write");
  async function load() {
    try {
      setMailbox(await api("/v1/mailbox"));
    } catch (error) {
      if (error.message === "Owner session required") setOwner(false);
      else if (error.message !== "Connect a mailbox first") throw error;
      setMailbox(null);
    }
  }
  useEffect(() => {
    act(load);
  }, []);
  if (mailbox === undefined) return null;
  const connect = owner && !mailbox;
  return (
    <section>
      <h2>Email</h2>
      {connect ? (
        <Mailbox act={act} mailbox={null} changed={load} />
      ) : (
        <>
          <div className={styles.views} role="group" aria-label="Email">
            {["Write", "Sent", ...(owner ? ["Mailbox"] : [])].map((name) => (
              <button
                key={name}
                aria-pressed={name === view}
                onClick={() => setView(name)}
              >
                {name}
              </button>
            ))}
          </div>
          {mailbox?.error && (
            <div className="notice">
              Sending is paused. {mailbox.error}
              <button onClick={() => setView("Mailbox")}>Check mailbox</button>
            </div>
          )}
          {view === "Write" && (
            <Write
              table={table}
              tableId={tableId}
              act={act}
              limit={mailbox?.daily_limit}
              sent={() => setView("Sent")}
            />
          )}
          {view === "Sent" && (
            <Sent table={table} tableId={tableId} act={act} />
          )}
          {view === "Mailbox" && (
            <Mailbox act={act} mailbox={mailbox} changed={load} />
          )}
        </>
      )}
    </section>
  );
}

function Write({ table, tableId, act, limit, sent }) {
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
      later: [],
    };
    // Keep an unsent email when someone looks at another page.
    const kept = JSON.parse(sessionStorage.getItem(saved) || "null");
    return kept && recipients.some(([value]) => value === kept.to)
      ? { ...empty, ...kept }
      : empty;
  });
  const [preview, setPreview] = useState(null);
  const [at, setAt] = useState(0);
  // The message box used last, where a detail is added: -1 is the first email.
  const writing = useRef(-1);
  const boxes = useRef({});
  const beside = useRef();
  function change(part) {
    const next = { ...draft, ...part };
    setDraft(next);
    setPreview(null);
    sessionStorage.setItem(saved, JSON.stringify(next));
  }
  useEffect(() => {
    // On a phone the preview is below the form.
    if (preview && beside.current.getBoundingClientRect().top > innerHeight / 2)
      beside.current.scrollIntoView();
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
  const request = (without) => ({
    ...(fromPeople
      ? { recipient_column_id: Number(draft.to.slice(7)) }
      : { recipient_field: draft.to.slice(6) }),
    subject: draft.subject,
    body: draft.body,
    follow_ups: draft.later.map(({ wait_days, body }) => ({
      wait_days: Number(wait_days),
      body,
    })),
    row_ids: chooseRows(table, draft.rows, without),
  });
  function show(without, start = 0) {
    act(async () => {
      const result = await api(base + "/preview", request(without)).catch(
        (error) => {
          if (error.message !== "Connect a mailbox first") throw error;
          throw new Error("Ask a workspace owner to connect a mailbox first.");
        },
      );
      change({ left: without });
      setPreview(result);
      setAt(Math.min(start, Math.max(0, result.emails.length - 1)));
    });
  }
  const changeLater = (i, part) =>
    change({
      later: draft.later.map((f, n) => (n === i ? { ...f, ...part } : f)),
    });
  function insert(name) {
    const i = draft.later[writing.current] ? writing.current : -1;
    const box = boxes.current[i];
    const { selectionStart: start, selectionEnd: end, value } = box;
    const added = `{{${name}}}`;
    const body = value.slice(0, start) + added + value.slice(end);
    if (i < 0) change({ body });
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
  return (
    <div className={styles.split}>
      <form
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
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
        <label>
          Subject
          <input
            required
            maxLength={300}
            value={draft.subject}
            onChange={(e) => change({ subject: e.target.value })}
          />
        </label>
        <label>
          Message
          <textarea
            {...message(-1)}
            rows={11}
            value={draft.body}
            onChange={(e) => change({ body: e.target.value })}
          />
        </label>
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
        {letter && (
          <>
            <div className={styles.pager}>
              <h3>
                Email {at + 1} of {count}
              </h3>
              <button disabled={!at} onClick={() => setAt(at - 1)}>
                Previous
              </button>
              <button disabled={at + 1 >= count} onClick={() => setAt(at + 1)}>
                Next
              </button>
            </div>
            <article className={styles.letter}>
              <dl>
                <dt>From</dt>
                <dd>
                  {preview.from_name} &lt;{preview.from_address}&gt;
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
                  <h4>
                    {days(f.wait_days)} later, if they haven’t replied
                  </h4>
                  <p>{f.body}</p>
                </div>
              ))}
            </article>
            <button onClick={() => show([...draft.left, letter.row_id], at)}>
              Leave out {nameOf(letter.row_id)}
            </button>
          </>
        )}
        {preview && !count && (
          <p className={styles.empty}>There is nobody to email in these rows.</p>
        )}
        {preview && (left.length > 0 || preview.skipped.length > 0) && (
          <div className={styles.skipped}>
            <h3>Not getting this email</h3>
            {left.length > 0 && (
              <Reason title="You left them out" names={left.map(nameOf)}>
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
                : "One goes out each minute" +
                  (limit
                    ? `, up to ${limit} a day. This takes ${pace(count, limit)}.`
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

function Reason({ title, names, children }) {
  return (
    <details>
      <summary>
        {title} <span>{names.length.toLocaleString()}</span>
      </summary>
      <p>{names.join(", ")}</p>
      {children}
    </details>
  );
}
