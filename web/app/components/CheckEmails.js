import { useEffect, useState } from "react";
import api, { isMember } from "../lib/api";
import {
  addOnce,
  canEmail,
  EMAIL_STATUS,
  emailCheck,
  emailField,
  emailWarnings,
  freeName,
  isSame,
  nameProblem,
  NOTHING_KNOWN,
} from "../lib/people";
import { call } from "../session";
import styles from "./AiColumn.module.css";

/* Shared with FindPeople */

/**
 * The saved keys, test mode and whether this person can add keys, read again each
 * time the form is opened. What cannot be read gives no warning.
 */
export function useServices(open, asksModel) {
  const [known, setKnown] = useState(NOTHING_KNOWN);
  useEffect(() => {
    if (!open) return;
    let closed = false;
    const read = (...request) => api(...request).catch(() => null);
    async function load() {
      const [keys, settings, member, preview] = await Promise.all([
        read("/keys"),
        read("/v1/settings"),
        isMember(),
        // Free, and saves nothing. It names the AI service the server uses.
        asksModel && read("/v1/builder/preview", { goal: "abc" }),
      ]);
      if (closed) return;
      setKnown({
        // Test mode needs no keys, so say nothing when that could not be read.
        keys: settings && keys,
        test_mode: !!settings?.test_mode,
        manage: !member,
        provider: preview?.columns?.find((c) => c.provider)?.provider,
      });
    }
    load();
    return () => {
      closed = true;
    };
  }, [open]);
  return known;
}

/** What to know before adding the column. None of it stops anyone. */
export function Services({ test_mode, warnings }) {
  const notes = test_mode
    ? ["Test mode is on, so the answers will be made up."]
    : warnings;
  return notes.map((text) => (
    <p key={text} className="notice">
      {text}
    </p>
  ));
}

// What was sent without a clear answer yet, by form and table. It outlives the
// form, because sending a column again under a new name would cost twice.
const unfinished = new Map();
export function useUnfinished(id) {
  const [sent, setSent] = useState(() => unfinished.get(id));
  return {
    sent,
    keep: (next) => unfinished.set(id, next),
    forget: () => unfinished.delete(id),
    show: () => setSent(unfinished.get(id)),
  };
}

const list = (tableId) => api(`/v1/tables/${tableId}/columns?limit=500`);

/** The table with its newest names, because the one on the page can be older. */
export async function newest(table, tableId) {
  const saved = await list(tableId).catch(() => []);
  return {
    ...table,
    fields: [...table.fields, ...saved.map((c) => c.name)],
    saved,
  };
}

/** Add a column once, also when an answer gets lost. See `addOnce`. */
export const addColumn = (tableId, kind, body, wasLost) =>
  addOnce({
    body,
    wasLost,
    // Unlike `api`, this says with which status the server refused.
    send: () => call(`/tables/${tableId}/${kind}`, body),
    list: () => list(tableId),
  });

export function refuse(problem) {
  if (problem) throw new Error(problem);
}

export function Lost({ name }) {
  return (
    <p className="notice">
      It is not clear yet whether “{name}” was added. “Try again” looks for it
      first, and adds it only when it is not there.
    </p>
  );
}

/* The form */

const MORE = {
  risky:
    ", such as a shared inbox, a full inbox or a domain that accepts everything",
};

/** Check the addresses in a field, and say yes or no for each one. */
export default function CheckEmails({ act, table, tableId, added, open }) {
  const services = useServices(open);
  // `step` is what happened last: "check sent", "check added" or "rule sent".
  const { sent, keep, forget, show } = useUnfinished("emails " + tableId);
  const [form, setForm] = useState({
    input_field: sent?.input_field ?? emailField(table),
    also: sent?.also ?? true,
    rule: sent?.typed,
  });
  const [latest, setLatest] = useState();
  const set = (field, value) => setForm((f) => ({ ...f, [field]: value }));

  const now = latest
    ? { ...table, fields: [...table.fields, ...latest.fields] }
    : table;
  // Suggestions follow the table until the person writes a name.
  const name = sent?.name ?? form.name ?? freeName("email_check", now);
  const lostRule = sent?.step === "rule sent";
  const rule = lostRule
    ? sent.rule
    : (form.rule ?? freeName("can_email", now, [name]));
  const checked = lostRule || sent?.step === "check added";

  async function look() {
    const next = await newest(table, tableId);
    setLatest(next);
    return next;
  }

  // Kept with what was typed, for someone who leaves and comes back.
  const asked = () => ({
    name,
    input_field: form.input_field,
    also: form.also,
    typed: form.rule,
  });
  async function addCheck() {
    if (!sent) {
      const names = await look();
      refuse(nameProblem(name, names));
      if (form.also) refuse(nameProblem(rule, names, [name]));
    }
    const check = asked();
    keep({ ...check, step: "check sent" });
    try {
      await addColumn(tableId, "research", emailCheck(check), !!sent);
    } catch (error) {
      if (!error.lost) forget();
      throw error;
    }
    keep({ ...check, step: "check added" });
  }

  async function addRule() {
    const check = asked();
    if (!lostRule) {
      const names = await look();
      // Someone who left during a slow save can find it done when they try again.
      if (names.saved.some((c) => isSame(c, canEmail(rule, name)))) return;
      refuse(nameProblem(rule, names, [name]));
    }
    keep({ ...check, rule, step: "rule sent" });
    try {
      await addColumn(tableId, "reasoning", canEmail(rule, name), lostRule);
    } catch (error) {
      if (!error.lost) keep({ ...check, step: "check added" });
      if (error.message === "Reference existing fact columns by name") {
        forget();
        throw new Error(`“${name}” is not in this table any more.`);
      }
      throw error;
    }
  }

  async function finish() {
    forget();
    await added();
  }

  function submit(e) {
    e.preventDefault();
    act(async () => {
      try {
        if (!checked) await addCheck();
        if (checked) await addRule();
        else if (form.also)
          await addRule().catch((error) => {
            const but = error.lost ? "." : `, but “${rule}” was not.`;
            throw new Error(`“${name}” was added${but} ${error.message}`);
          });
      } catch (error) {
        show();
        throw error;
      }
      await finish();
    });
  }

  const yesOrNo = (
    <>
      <label>
        Name of the yes or no column
        <input
          required
          maxLength={63}
          disabled={lostRule}
          value={rule}
          onChange={(e) => set("rule", e.target.value)}
        />
      </label>
      <p>
        Valid, risky and unknown addresses count as yes, and invalid ones as no.
        Rows that are blank or not checked yet stay blank. To skip those and the
        invalid ones, choose “Where {rule || "can_email"} is yes” on the Email
        page.
      </p>
    </>
  );

  if (checked)
    return (
      <div className={styles.split}>
        <form className={styles.form} onSubmit={submit}>
          <h2>Check email addresses</h2>
          <p className="notice">
            “{name}” was added.
            {!lostRule && " The yes or no column was not added yet."}
          </p>
          {yesOrNo}
          {lostRule && <Lost name={rule} />}
          <div className={styles.actions}>
            <button className="primary">Add the yes or no column</button>
            <button type="button" onClick={() => act(finish)}>
              Show the column
            </button>
          </div>
        </form>
      </div>
    );
  return (
    <div className={styles.split}>
      <form className={styles.form} onSubmit={submit}>
        <h2>Check email addresses</h2>
        <p>It asks Reoon about each address, and gives one of four answers:</p>
        <ul className={styles.whole}>
          {Object.entries(EMAIL_STATUS).map(([status, meaning]) => (
            <li key={status}>
              <b>{status}</b>: {meaning}
              {MORE[status]}
            </li>
          ))}
        </ul>
        <p>
          A blank address stays blank and a badly written one is invalid, both
          for free. The estimate still counts them, so the real price can be
          lower.
        </p>
        <label>
          The address is in
          <select
            required
            disabled={!!sent}
            value={form.input_field}
            onChange={(e) => set("input_field", e.target.value)}
          >
            <option value="" disabled>
              Choose a field
            </option>
            {table.fields.map((f) => (
              <option key={f}>{f}</option>
            ))}
          </select>
        </label>
        <label>
          Column name
          <input
            required
            maxLength={63}
            disabled={!!sent}
            value={name}
            onChange={(e) => set("name", e.target.value)}
          />
        </label>
        <fieldset>
          <label>
            <input
              type="checkbox"
              checked={form.also}
              onChange={(e) => set("also", e.target.checked)}
            />
            Also add a yes or no column for the addresses you can write to
          </label>
        </fieldset>
        {form.also && yesOrNo}
        <Services {...services} warnings={emailWarnings(services)} />
        {sent && <Lost name={name} />}
        <div className={styles.actions}>
          <button className="primary">
            {sent ? "Try again" : form.also ? "Add 2 columns" : "Add column"}
          </button>
        </div>
      </form>
    </div>
  );
}
