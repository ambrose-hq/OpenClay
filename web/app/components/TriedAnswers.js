import { show } from "../lib/http";
import styles from "./AiColumn.module.css";

/** What a new column would say for the first few rows. */
export default function TriedAnswers({ heading, table, answers, blank, note }) {
  const title = (id) =>
    table.rows.find((r) => r.id === id)?.inputs[table.fields[0]] || "Row " + id;
  return (
    <section className={styles.result} aria-live="polite">
      <h2>{heading}</h2>
      <dl className={styles.answers}>
        {answers.map(({ row_id, value }) => (
          <div key={row_id}>
            <dt>{title(row_id)}</dt>
            {value === null ? (
              <dd className={styles.blank}>{blank}</dd>
            ) : (
              <dd>
                {Array.isArray(value)
                  ? value.map(show).join(", ")
                  : value === true
                    ? "Yes"
                    : value === false
                      ? "No"
                      : String(value)}
              </dd>
            )}
          </div>
        ))}
      </dl>
      <p className={styles.cost}>{note}</p>
    </section>
  );
}
