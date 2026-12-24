import { useMemo, useState, useSyncExternalStore } from "react";
import { cellOrder, isWeak, show, verdict, weakCounts } from "../lib/format";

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

function Heading({ column, corrected, weak }) {
  return (
    <th className={column.value_type === "number" ? "num" : undefined}>
      <div>
        <span>{column.name}</span>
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

export default function Grid({ table, inspect, tag, note }) {
  const [first, setFirst] = useState(0);
  const start = Math.max(0, first - 6);
  const { rows, corrected } = table;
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
  return (
    <div
      className="grid"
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
            {cells.map(({ key, field, column }) =>
              column ? (
                <Heading
                  key={key}
                  column={column}
                  corrected={corrected[column.id]}
                  weak={weak[column.id]}
                />
              ) : (
                <th key={key}>
                  {field ?? (key === "tags" ? "Segments" : "Note")}
                </th>
              ),
            )}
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
