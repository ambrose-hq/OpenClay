import {
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { sorts, targets } from "../lib/filters";
import {
  cellOrder,
  heading,
  isWeak,
  show,
  verdict,
  weakCounts,
} from "../lib/format";
import styles from "./Filters.module.css";

const spacer = { padding: 0, border: 0 };

// The same width as in the styles.
const PHONE = "(max-width: 40rem)";
function watchWidth(changed) {
  const phone = matchMedia(PHONE);
  phone.addEventListener("change", changed);
  return () => phone.removeEventListener("change", changed);
}

function Labels({ children }) {
  const texts = children.filter(Boolean);
  if (!texts.length) return null;
  return (
    <span className="labels">
      {texts.map((text) => (
        <small key={text}>{text}</small>
      ))}
    </span>
  );
}

function Heading({ target, researched, order, sort, corrected, weak }) {
  const { name, type } = target;
  return (
    <th
      className={type === "number" ? "num" : undefined}
      data-researched={researched || undefined}
      aria-sort={order && (order === "desc" ? "descending" : "ascending")}
    >
      <div>
        <span className={styles.name}>
          {/* Formulas and filters use the name as it is, so hovering shows it. */}
          <button
            type="button"
            className={styles.sort}
            title={name}
            onClick={sort}
          >
            {heading(name)}
          </button>
          {order && (
            <span className={styles.arrow} aria-hidden>
              {order === "desc" ? "↓" : "↑"}
            </span>
          )}
        </span>
        <Labels>
          {corrected > 0 && `${corrected.toLocaleString()} corrected`}
          {weak > 0 && `${weak.toLocaleString()} weak`}
        </Labels>
      </div>
    </th>
  );
}

function Answer({ row, column, inspect }) {
  const value = row.values[column.id];
  const weak = isWeak(row, column);
  const stale = row.outdated.includes(column.id);
  return (
    <td
      className={column.value_type === "number" ? "num" : undefined}
      data-answer={verdict(column, value, weak)}
      data-stale={stale || undefined}
    >
      <button onClick={() => inspect(row, column)}>
        <span className="answer">{show(value ?? undefined)}</span>
        <Labels>
          {weak && "weak proof"}
          {stale && "out of date"}
        </Labels>
      </button>
    </td>
  );
}

/**
 * `rows` are the ones to list. The counts in the headings are for the whole
 * table. `query` is what the rows on screen answer.
 */
export default function Grid({
  table,
  rows,
  query,
  waiting,
  sortBy,
  inspect,
  tag,
  note,
}) {
  const [first, setFirst] = useState(0);
  const box = useRef(null);
  // Fewer rows can be left than were scrolled past.
  const start = Math.max(0, Math.min(first, rows.length - 38) - 6);
  const { corrected } = table;
  const end = Math.min(rows.length, start + 44);
  const phone = useSyncExternalStore(
    watchWidth,
    () => matchMedia(PHONE).matches,
    () => false,
  );
  // Scrolling draws the table again, so these read every row only once.
  const weak = useMemo(() => weakCounts(table), [table]);
  const cells = useMemo(
    () =>
      cellOrder(
        table,
        phone,
        table.rows.some((row) => row.domain),
      ),
    [table, phone],
  );
  const known = new Map(targets(table).map((t) => [t.key, t]));
  // Another filter or order starts at the top. The same one read again does not.
  useLayoutEffect(() => {
    box.current.scrollTop = 0;
    setFirst(0);
  }, [query]);
  return (
    <div
      ref={box}
      className={waiting ? "grid " + styles.waiting : "grid"}
      aria-busy={waiting || undefined}
      onScroll={(e) => {
        const grid = e.currentTarget;
        // The styles set the height of a row, and the header is one row.
        const row = grid.querySelector("th").getBoundingClientRect().height;
        setFirst(Math.floor(grid.scrollTop / row));
      }}
      // On phones the pinned first column can cover the cell that Tab reached.
      onKeyUp={(e) => {
        if (e.key === "Tab")
          e.target.scrollIntoView({ block: "nearest", inline: "nearest" });
      }}
    >
      <table aria-label={table.name} aria-rowcount={rows.length + 1}>
        <thead>
          <tr>
            {cells.map(({ key, column }) => {
              const target = known.get(key);
              if (!target)
                return (
                  <th key={key}>{key === "tags" ? "Segments" : "Note"}</th>
                );
              return (
                <Heading
                  key={key}
                  target={target}
                  researched={!!column}
                  // One arrow at most. The words above say the rest.
                  order={
                    query.sort.length && sorts(query.sort[0], target)
                      ? query.sort[0].direction
                      : undefined
                  }
                  sort={() => sortBy(target)}
                  corrected={column && corrected[column.id]}
                  weak={column && weak[column.id]}
                />
              );
            })}
          </tr>
        </thead>
        <tbody>
          <tr aria-hidden>
            <td style={{ ...spacer, height: `calc(var(--row) * ${start})` }} />
          </tr>
          {rows.slice(start, end).map((row, i) => (
            <tr key={row.id} aria-rowindex={start + i + 2}>
              {cells.map(({ key, field, column }) => {
                if (column)
                  return (
                    <Answer
                      key={key}
                      row={row}
                      column={column}
                      inspect={inspect}
                    />
                  );
                if (field !== undefined)
                  return (
                    <td key={key} title={row.inputs[field]}>
                      {row.inputs[field]}
                    </td>
                  );
                if (key === "tags")
                  return (
                    <td key={key} className="aside">
                      <button onClick={() => tag(row)}>
                        {row.tags.join(", ") || "Add tag"}
                      </button>
                    </td>
                  );
                return (
                  <td
                    key={key}
                    className="aside"
                    title={row.account_note || undefined}
                  >
                    {row.domain && (
                      <button onClick={() => note(row)}>
                        {row.account_note || "Add note"}
                      </button>
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
          <tr aria-hidden>
            <td
              style={{
                ...spacer,
                height: `calc(var(--row) * ${rows.length - end})`,
              }}
            />
          </tr>
        </tbody>
      </table>
    </div>
  );
}
