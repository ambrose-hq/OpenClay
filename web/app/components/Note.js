import { useEffect, useRef, useState } from "react";
import api from "../lib/api";
import styles from "./History.module.css";

export default function Note({ row, changed, close }) {
  const ref = useRef();
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const path = "/v1/account-notes/" + encodeURIComponent(row.domain);
  useEffect(() => ref.current.showModal(), []);
  async function send(...request) {
    setError("");
    setSaving(true);
    try {
      await api(path, ...request);
      await changed();
      ref.current.close();
    } catch (failure) {
      setError(failure.message);
      setSaving(false);
    }
  }
  return (
    <dialog ref={ref} onClose={close} className={styles.drawer}>
      <header className={styles.head}>
        <div>
          <h2>Note</h2>
          <p>{row.domain}</p>
        </div>
        <button type="button" onClick={() => ref.current.close()}>
          Close
        </button>
      </header>
      <form
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
          send({ text: new FormData(e.currentTarget).get("text") }, "PUT");
        }}
      >
        <label>
          What should your team remember about this company?
          <textarea
            name="text"
            rows={8}
            required
            maxLength={5000}
            autoFocus
            defaultValue={row.account_note || ""}
          />
        </label>
        <p className={styles.note}>
          Your workspace sees this note in every table that lists this company.
          It is left out of exports.
        </p>
        {error && <p role="alert">{error}</p>}
        <div>
          <button className={styles.primary} disabled={saving}>
            {saving ? "Saving…" : "Save note"}
          </button>
          {row.account_note && (
            <button
              type="button"
              disabled={saving}
              onClick={() => send(null, "DELETE")}
            >
              Delete note
            </button>
          )}
        </div>
      </form>
    </dialog>
  );
}
