import { useEffect, useRef, useState } from "react";
import api from "../lib/api";
import { EVERYTHING, notes, priceText, select } from "../lib/choices";
import { describe, plainly } from "../lib/filters";
import { estimateRun } from "../lib/runs";
import { ignoreSecondTap } from "../lib/taps";

/** One question, with its choices as [value, words] and what they mean. */
function Question({ title, name, options, value, choose, note, children }) {
  return (
    <fieldset>
      <legend>{title}</legend>
      {options.map(([option, words, off]) => (
        <label key={option}>
          <input
            type="radio"
            name={"run " + name}
            checked={value === option}
            disabled={off}
            onChange={() => choose({ [name]: option })}
          />
          <span>{words}</span>
        </label>
      ))}
      {children}
      {note && <p>{note}</p>}
    </fieldset>
  );
}

/**
 * Choose what to run and see the price before it starts. The start button sends
 * the same selection that was priced, and is off until that price has arrived.
 */
export default function RunChoices({
  base,
  table,
  onGrid,
  query,
  matching,
  problem,
  limits,
  reload,
  start,
  started,
  cancel,
}) {
  const [choice, setChoice] = useState(EVERYTHING);
  const [price, setPrice] = useState(null);
  const panel = useRef(null),
    said = useRef(null);
  const choose = (change) => setChoice((now) => ({ ...now, ...change }));
  // The filters only mean something next to the rows they leave.
  const filters = onGrid ? query.filters : [];
  const { rows, columns } = table;
  const made = select(choice, { filters, matching, problem, columns });
  const key = made.selection && JSON.stringify(made.selection);
  const known = price && price.key === key && price.rows === rows && price;
  const about = notes(choice, { sorted: query.sort.length > 0 });
  const hidden = columns.filter((c) => c.hidden).length;

  useEffect(() => {
    panel.current.querySelector("input").focus();
  }, []);
  // With the last filter gone the person has to choose again.
  useEffect(() => {
    if (!filters.length && choice.rows === "matching") choose({ rows: "" });
  }, [filters.length, choice.rows]);
  useEffect(() => {
    if (!key) return;
    const { selection } = made;
    let old = false;
    // Typing a number does not need a price for each digit.
    const timer = setTimeout(async () => {
      let answer;
      try {
        const reply = await estimateRun(base, selection);
        const keys =
          reply.estimated_cost === null
            ? await api("/keys").catch(() => [])
            : [];
        const missing = keys.flatMap((k) => k.missing_prices || []);
        answer = { selection, reply, missing };
      } catch (e) {
        answer = { error: plainly(e.message) };
      }
      if (!old) setPrice({ key, rows, ...answer });
    }, 200);
    return () => {
      old = true;
      clearTimeout(timer);
    };
  }, [key, rows]);

  const lines = made.problem
    ? [made.problem]
    : !known
      ? ["Working out the price…"]
      : known.error
        ? [`The price could not be worked out. ${known.error}`]
        : priceText(known.reply, {
            selection: known.selection,
            budget: limits.budget,
            each: limits.cell_budget,
            missing: known.missing,
            columns: columns.length,
          });
  return (
    <section
      ref={panel}
      className="choose"
      aria-label="What to run"
      onKeyDown={(e) => e.key === "Escape" && cancel()}
    >
      <Question
        title="Which rows?"
        name="rows"
        value={choice.rows}
        choose={choose}
        options={[
          ["every", "Every row"],
          ...(filters.length
            ? [
                [
                  "matching",
                  "Rows that match: " +
                    filters.map((f) => describe(f, table)).join(", and "),
                  matching === undefined && choice.rows !== "matching",
                ],
              ]
            : []),
        ]}
        note={
          !onGrid && query.filters.length > 0
            ? "The filters on the Grid are not used here. To run only the rows that match, start from the Grid."
            : // Once chosen, the reason is where the price would be.
              filters.length > 0 && choice.rows !== "matching" && problem
        }
      />
      <Question
        title="How many?"
        name="many"
        value={choice.many}
        choose={choose}
        options={[
          ["all", "All of them"],
          ["first", "Only the first"],
        ]}
        note={about.many}
      >
        <label className="first">
          <input
            type="number"
            min="1"
            step="1"
            aria-label="How many rows"
            aria-describedby="run-price"
            value={choice.first}
            // It already holds a number, so a click alone chooses it.
            onClick={() => choose({ many: "first" })}
            onChange={(e) => choose({ many: "first", first: e.target.value })}
          />
          rows
        </label>
      </Question>
      <Question
        title="Which answers?"
        name="only"
        value={choice.only}
        choose={choose}
        options={[
          ["all", "All answers"],
          ["blank", "Only empty ones"],
          ["failed", "Only ones whose last try failed"],
        ]}
        note={about.only}
      />
      <Question
        title="Which columns?"
        name="which"
        value={choice.which}
        choose={choose}
        options={[
          [
            "all",
            "Every column" + (hidden > 0 ? `, including ${hidden} hidden` : ""),
          ],
          ["some", "Only the ones I tick"],
        ]}
        note={about.which}
      >
        {choice.which === "some" && (
          <div className="ticks" role="group" aria-label="Columns to run">
            {columns.map((c) => (
              <label key={c.id}>
                <input
                  type="checkbox"
                  checked={choice.ids.includes(c.id)}
                  onChange={(e) =>
                    choose({
                      ids: e.target.checked
                        ? [...choice.ids, c.id]
                        : choice.ids.filter((id) => id !== c.id),
                    })
                  }
                />
                <span>{c.name + (c.hidden ? " (hidden)" : "")}</span>
              </label>
            ))}
          </div>
        )}
      </Question>
      <div className="price">
        <div role="status" id="run-price" ref={said} tabIndex={-1}>
          {lines.map((line) => (
            <p key={line}>{line}</p>
          ))}
        </div>
        {/* Not a form, so holding Enter on "Start run" cannot start one. */}
        <button
          type="button"
          className="primary"
          disabled={!known?.reply?.rows}
          onClick={async () => {
            await start(known.selection);
            // Still here means refused. Not back on this button, or holding
            // Enter would ask again and again. The page shows the reason at the
            // top, so do not scroll away from it.
            setTimeout(() =>
              said.current
                ? said.current.focus({ preventScroll: true })
                : started(),
            );
          }}
        >
          Start now
        </button>
        {known?.error && (
          <button
            type="button"
            onClick={() => {
              const failed = price;
              setPrice(null);
              said.current.focus();
              // New rows ask for the price again. Meanwhile another choice can
              // have its own price, which this error must not replace.
              reload().catch((e) =>
                setPrice(
                  (now) => now || { ...failed, error: plainly(e.message) },
                ),
              );
            }}
          >
            Try again
          </button>
        )}
        <button
          type="button"
          onClick={(e) => {
            ignoreSecondTap(e);
            cancel();
          }}
        >
          Cancel
        </button>
      </div>
    </section>
  );
}
