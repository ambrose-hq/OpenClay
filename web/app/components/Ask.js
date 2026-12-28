import { useRef, useState } from "react";
import api from "../lib/api";
import { headline, ideas, notes, reading } from "../lib/ask";
import { isWeak, money, show, verdict } from "../lib/format";
import styles from "./Ask.module.css";

function Rows({ answer, table, inspect }) {
  const known = new Map(table.rows.map((row) => [row.id, row]));
  const columns = new Map(table.columns.map((c) => [c.name, c]));
  return (
    <div className={styles.rows}>
      <table>
        <thead>
          <tr>
            {answer.columns.map((name) => (
              <th
                key={name}
                className={
                  columns.get(name)?.value_type === "number" ? "num" : undefined
                }
              >
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {answer.rows.map((row) => (
            <tr key={row.id}>
              {answer.columns.map((name) => {
                const column = columns.get(name);
                const value = row.values[name];
                if (!column || !known.has(row.id))
                  return (
                    <td key={name} title={value ?? undefined}>
                      {value}
                    </td>
                  );
                const weak = isWeak(known.get(row.id), column);
                return (
                  <td
                    key={name}
                    className={
                      column.value_type === "number" ? "num" : undefined
                    }
                    data-answer={verdict(column, value, weak)}
                  >
                    <button onClick={() => inspect(known.get(row.id), column)}>
                      <span className="answer">{show(value ?? undefined)}</span>
                      {weak && <small>weak proof</small>}
                    </button>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Groups({ answer }) {
  const { by, answer: kind, column } = answer.plan;
  const counted = !["sum", "average", "min", "max"].includes(kind);
  return (
    <div className={styles.rows}>
      <table>
        <thead>
          <tr>
            <th>{by}</th>
            {!counted && (
              <th className="num">
                {kind} {column}
              </th>
            )}
            <th className="num">Rows</th>
          </tr>
        </thead>
        <tbody>
          {answer.groups.map((g) => (
            <tr key={g.name ?? ""}>
              <td>{g.name ?? "Empty"}</td>
              {!counted && (
                <td className="num">
                  {g.value == null
                    ? "—"
                    : g.value.toLocaleString("en-US", {
                        maximumFractionDigits: 2,
                      })}
                </td>
              )}
              <td className="num">{g.rows.toLocaleString("en-US")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Turns a question the table cannot answer into a column that can. */
function Missing({ plan, table, act, tableId, added }) {
  const start = table.fields.find((f) => f === "domain") || table.fields[0];
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.currentTarget));
        act(async () => {
          await api("/tables/" + tableId + "/research", {
            ...data,
            source: "web",
            checker: true,
          });
          await added();
        }, data);
      }}
    >
      <p>
        No column in this table holds that yet. Add one, and each answer comes
        with its source. Nothing is spent until you start a run.
      </p>
      <label>
        Question for each row
        <input name="prompt" required defaultValue={plan.message || ""} />
      </label>
      <label>
        Column name
        <input name="name" required defaultValue={plan.column || ""} />
      </label>
      <label>
        Look it up using
        <select name="input_field" defaultValue={start}>
          {table.fields.map((f) => (
            <option key={f}>{f}</option>
          ))}
        </select>
      </label>
      <button>Add column</button>
    </form>
  );
}

function Answer({ answer, table, inspect, ...rest }) {
  const { plan } = answer;
  if (plan.answer === "missing")
    return <Missing plan={plan} table={table} {...rest} />;
  if (plan.answer === "unclear")
    return <p>{plan.message || "This could not be read. Try other words."}</p>;
  const { figure, label } = headline(answer);
  const warnings = notes(answer);
  const rows = !!answer.rows.length && (
    <Rows answer={answer} table={table} inspect={inspect} />
  );
  // A list is the answer. Behind a total, the rows are there to check it.
  const listed = ["list", "read", "min", "max"].includes(plan.answer);
  return (
    <>
      {answer.text ? (
        <p className={styles.text}>{answer.text}</p>
      ) : (
        <p className={styles.head}>
          {figure && <b>{figure}</b>} {label}
        </p>
      )}
      <p className={styles.reading}>
        {plan.follow_up ? "Continued" : "Read"} as: {reading(plan)}.
      </p>
      {!!warnings.length && (
        <ul className={styles.notes}>
          {warnings.map((text) => (
            <li key={text}>{text}</li>
          ))}
        </ul>
      )}
      {!!answer.groups.length && <Groups answer={answer} />}
      {rows &&
        (listed && !plan.by ? (
          rows
        ) : (
          <details>
            <summary>
              {answer.rows.length < answer.matched
                ? `Show the first ${answer.rows.length} rows`
                : "Show the rows"}
            </summary>
            {rows}
          </details>
        ))}
    </>
  );
}

export default function Ask({ hidden, act, table, tableId, inspect, added }) {
  const [turns, setTurns] = useState([]);
  const [question, setQuestion] = useState("");
  const box = useRef(null);
  function ask(text) {
    act(async () => {
      const answer = await api("/v1/tables/" + tableId + "/ask", {
        question: text,
        earlier: turns
          .slice(0, 6)
          .reverse()
          .map((t) => ({ question: t.question, plan: t.answer.plan })),
      });
      setTurns([{ question: text, answer }, ...turns]);
      setQuestion("");
    }).then(() => {
      // The page switches its fields off while it works, which drops the cursor.
      // Not on a phone, where the keyboard would cover the answer.
      if (matchMedia("(hover: hover)").matches)
        setTimeout(() => box.current?.focus());
    });
  }
  return (
    <section hidden={hidden}>
      <h2>Ask about {table.name}</h2>
      <form
        className={styles.ask}
        onSubmit={(e) => {
          e.preventDefault();
          ask(question.trim());
        }}
      >
        <label>
          Your question
          <input
            ref={box}
            required
            minLength={2}
            maxLength={1000}
            value={question}
            placeholder={
              turns.length ? "Ask more, like “only the largest 5”" : undefined
            }
            onChange={(e) => setQuestion(e.target.value)}
          />
        </label>
        <button>Ask</button>
      </form>
      {turns.length ? (
        <button
          onClick={() => {
            setTurns([]);
            box.current.focus();
          }}
        >
          Start over
        </button>
      ) : (
        <>
          <div className={styles.ideas}>
            {ideas(table).map((text) => (
              <button key={text} onClick={() => ask(text)}>
                {text}
              </button>
            ))}
          </div>
          <p className={styles.reading}>
            Each question can spend up to $0.05 with your AI key. These examples
            can too.
          </p>
        </>
      )}
      <ol className={styles.turns} aria-live="polite">
        {turns.map(({ question, answer }, i) => (
          <li key={turns.length - i}>
            <h3>{question}</h3>
            <Answer
              answer={answer}
              table={table}
              inspect={inspect}
              act={act}
              tableId={tableId}
              added={added}
            />
            <small className={styles.reading}>
              {answer.test_mode ? "Test answer, " : ""}
              {money(answer.cost)} spent
            </small>
          </li>
        ))}
      </ol>
    </section>
  );
}
