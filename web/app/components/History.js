import { useEffect, useRef, useState } from "react";
import api from "../lib/api";
import { changeText, parseAnswer } from "../lib/answers";
import { checkText, money, rejected, show, verdict } from "../lib/format";
import { isPeople } from "../lib/people";
import { lastTryText } from "../lib/reasons";
import { lastTry } from "../lib/runs";
import styles from "./History.module.css";
import People from "./People";

const plain = (value) =>
  value === true ? "Yes" : value === false ? "No" : show(value);

const Weak = () => (
  <p className={styles.notice}>
    Weak proof: the checker did not accept a quote behind this answer.
  </p>
);

function Evidence({ items }) {
  return items.map((e, i) => (
    <blockquote key={i} className={styles.quote}>
      <p>{e.quote}</p>
      {/^https?:\/\//i.test(e.url) ? (
        <a href={e.url} target="_blank" rel="noreferrer">
          {e.url}
        </a>
      ) : (
        <span>{e.url.replace(/^input:/, "Imported field: ")}</span>
      )}
      {checkText(e) && (
        <span className={e.check?.flagged ? styles.rejected : undefined}>
          {checkText(e)}
        </span>
      )}
    </blockquote>
  ));
}

function CorrectionForm({ type, path, done, cancel }) {
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  async function submit(e) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    setError("");
    setSaving(true);
    try {
      const reason = form.get("reason").trim();
      await api(
        path,
        {
          value: parseAnswer(type, form.get("value")),
          ...(reason && { reason }),
        },
        "PUT",
      );
      await done();
    } catch (failure) {
      setError(failure.message);
      setSaving(false);
    }
  }
  return (
    <form className={styles.form} onSubmit={submit}>
      <label>
        Right answer
        {type === "bool" ? (
          <select name="value" autoFocus>
            <option value="true">Yes</option>
            <option value="false">No</option>
          </select>
        ) : (
          <input
            name="value"
            required
            autoFocus
            type={type === "date" ? "date" : "text"}
            inputMode={type === "number" ? "decimal" : undefined}
            placeholder={type === "list" ? "Separate items with commas" : ""}
          />
        )}
      </label>
      <label>
        How do you know? (optional)
        <input name="reason" maxLength={1000} />
      </label>
      {error && <p role="alert">{error}</p>}
      <div>
        <button className={styles.primary} disabled={saving}>
          {saving ? "Saving…" : "Save correction"}
        </button>
        <button type="button" onClick={cancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

/**
 * Whether the column finds people. Undefined while the server is asked, and
 * false when it cannot say. A people column always holds lists.
 */
function useFindsPeople(base, column) {
  const [finds, setFinds] = useState(
    column.value_type === "list" ? undefined : false,
  );
  useEffect(() => {
    if (finds === undefined)
      api("/v1" + base + "/columns?limit=500")
        .then((all) =>
          setFinds(all.find((c) => c.id === column.id)?.source === "contacts"),
        )
        .catch(() => setFinds(false));
  }, []);
  return finds;
}

export default function History({ base, row, column, title, changed, close }) {
  const ref = useRef();
  const [history, setHistory] = useState(null);
  const [similar, setSimilar] = useState([]);
  const [last, setLast] = useState(null);
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState("");
  const findsPeople = useFindsPeople(base, column);
  const path = `${base}/cells/${row.id}/${column.id}`;
  async function load() {
    const [answers, peers, tried] = await Promise.all([
      api(path),
      column.kind === "reasoning" ? api("/v1" + path + "/similar") : [],
      lastTry(path),
    ]);
    setHistory(answers);
    setSimilar(peers);
    setLast(tried);
  }
  useEffect(() => {
    ref.current.showModal();
    load().catch((failure) => setError(failure.message));
  }, []);
  async function refresh() {
    await load();
    setEditing(false);
    await changed();
  }
  const current = history?.find((h) => h.current);
  const past = history?.filter((h) => !h.current) || [];
  const corrected = current?.change?.kind === "user_correction";
  const weak = !!current && rejected(current.evidence);
  const people = isPeople(current?.value);
  const why = lastTryText(last, !!current);
  // A correction is a plain list. It would replace a person and lose the email.
  const correctable =
    findsPeople === false && !people && !isPeople(current?.change?.original);
  return (
    <dialog ref={ref} onClose={close} className={styles.drawer}>
      <header className={styles.head}>
        <div>
          <h2>{column.name}</h2>
          <p>{title}</p>
        </div>
        <button onClick={() => ref.current.close()}>Close</button>
      </header>
      {error && <p role="alert">{error}</p>}
      {!history && !error && <p role="status">Loading…</p>}
      {history && (
        <section className={styles.current}>
          {people ? (
            <People value={current.value} />
          ) : !current && why ? null : (
            <p
              className={styles.value}
              data-answer={verdict(column, current?.value, weak)}
              data-stale={row.outdated.includes(column.id) || undefined}
            >
              {current ? plain(current.value) : "No answer yet"}
            </p>
          )}
          {current && (
            <p className={styles.note}>
              {changeText(current.change, column.kind)}
              {corrected &&
                current.change.original != null &&
                `. It was ${plain(current.change.original)}`}
              {current.change?.reason && `. Reason: ${current.change.reason}`}
            </p>
          )}
          {why && (
            <p className={styles.notice} role="status">
              {why}
            </p>
          )}
          {row.outdated.includes(column.id) && (
            <p className={styles.notice}>
              Out of date: the question, or a fact behind this answer, changed.
              Update it from the table.
            </p>
          )}
          {weak && <Weak />}
          {current && !people && <Evidence items={current.evidence} />}
          {editing ? (
            <CorrectionForm
              type={column.value_type}
              path={"/v1" + path + "/correction"}
              done={refresh}
              cancel={() => setEditing(false)}
            />
          ) : (
            <div className={styles.actions}>
              {correctable && (
                <button onClick={() => setEditing(true)}>
                  {current ? "Correct this answer" : "Add the answer"}
                </button>
              )}
              {corrected && (
                <button
                  onClick={() =>
                    api("/v1" + path + "/correction", null, "DELETE")
                      .then(refresh)
                      .catch((failure) => setError(failure.message))
                  }
                >
                  Remove correction
                </button>
              )}
            </div>
          )}
          {corrected && (
            <p className={styles.note}>
              Runs and refreshes keep this answer until you remove the
              correction.
            </p>
          )}
        </section>
      )}
      {!!similar.length && (
        <section>
          <h3>Similar companies</h3>
          <ul className={styles.list}>
            {similar.map((peer) => (
              <li key={peer.table_id + "-" + peer.row_id}>
                <strong>{peer.key}</strong> {plain(peer.judgment)}
                <span>
                  {peer.industry}, {peer.employees.toLocaleString()} employees
                  {peer.corrected && ", corrected by a person"}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {!!past.length && (
        <section>
          <h3>Earlier answers</h3>
          {past.map((h) => (
            <details key={h.id} className={styles.past}>
              <summary>
                <strong>{plain(h.value)}</strong>
                <span>
                  {new Date(h.date).toLocaleDateString()} ·{" "}
                  {h.scenario ? "Simulate preview" : changeText(h.change, column.kind)}
                </span>
              </summary>
              <p className={styles.note}>
                {h.model || "No model used"} · {money(h.cost)}
                {h.rule !== "default" && ` · Rule: ${h.rule}`}
              </p>
              {rejected(h.evidence) && <Weak />}
              {isPeople(h.value) ? (
                <People value={h.value} />
              ) : (
                <Evidence items={h.evidence} />
              )}
            </details>
          ))}
        </section>
      )}
    </dialog>
  );
}
