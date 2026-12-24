import { useState } from "react";
import { show, verdict } from "../lib/format";

const spacer = { padding: 0, border: 0 };

export default function Grid({ table, inspect, tag, note }) {
  const [first, setFirst] = useState(0);
  const start = Math.max(0, first - 6);
  const { fields, columns, rows, corrected } = table;
  const hasCompanies = rows.some((row) => row.domain);
  const end = Math.min(rows.length, start + 44);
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
            {fields.map((f) => (
              <th key={f}>{f}</th>
            ))}
            <th>Segments</th>
            {hasCompanies && <th>Note</th>}
            {columns.map((c) => (
              <th
                key={c.id}
                className={c.value_type === "number" ? "num" : undefined}
              >
                {c.name}
                {corrected[c.id] > 0 && (
                  <small>{corrected[c.id].toLocaleString()} corrected</small>
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr aria-hidden>
            <td style={{ ...spacer, height: `calc(var(--row) * ${start})` }} />
          </tr>
          {rows.slice(start, end).map((row, i) => (
            <tr key={row.id} aria-rowindex={start + i + 2}>
              {fields.map((f) => (
                <td key={f} title={row.inputs[f]}>
                  {row.inputs[f]}
                </td>
              ))}
              <td className="aside">
                <button onClick={() => tag(row)}>
                  {row.tags.join(", ") || "Add tag"}
                </button>
              </td>
              {hasCompanies && (
                <td className="aside" title={row.account_note || undefined}>
                  {row.domain && (
                    <button onClick={() => note(row)}>
                      {row.account_note || "Add note"}
                    </button>
                  )}
                </td>
              )}
              {columns.map((c) => (
                <td
                  key={c.id}
                  className={c.value_type === "number" ? "num" : undefined}
                  data-answer={verdict(c, row.values[c.id])}
                  data-stale={row.outdated.includes(c.id) || undefined}
                >
                  <button onClick={() => inspect(row, c)}>
                    <span className="answer">{show(row.values[c.id])}</span>
                    {row.outdated.includes(c.id) && <small>out of date</small>}
                  </button>
                </td>
              ))}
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
