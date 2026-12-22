import { useState } from "react";
import { show } from "../lib/format";

export default function Grid({ table, inspect, tag }) {
  const [top, setTop] = useState(0);
  const start = Math.max(0, Math.floor(top / 36) - 6);
  const { fields, columns, rows } = table;
  const end = Math.min(rows.length, start + 44);
  return (
    <div className="grid" onScroll={(e) => setTop(e.currentTarget.scrollTop)}>
      <table aria-label={table.name} aria-rowcount={rows.length + 1}>
        <thead>
          <tr>
            {fields.map((f) => (
              <th key={f}>{f}</th>
            ))}
            <th>Segments</th>
            {columns.map((c) => (
              <th key={c.id}>{c.name}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr aria-hidden>
            <td style={{ height: start * 36, padding: 0, border: 0 }} />
          </tr>
          {rows.slice(start, end).map((row, i) => (
            <tr key={row.id} aria-rowindex={start + i + 2}>
              {fields.map((f) => (
                <td key={f} title={row.inputs[f]}>
                  {row.inputs[f]}
                </td>
              ))}
              <td>
                <button onClick={() => tag(row)}>
                  {row.tags.join(", ") || "Add tag"}
                </button>
              </td>
              {columns.map((c) => (
                <td key={c.id}>
                  <button onClick={() => inspect(row, c)}>
                    {show(row.values[c.id])}
                  </button>
                </td>
              ))}
            </tr>
          ))}
          <tr aria-hidden>
            <td
              style={{
                height: (rows.length - end) * 36,
                padding: 0,
                border: 0,
              }}
            />
          </tr>
        </tbody>
      </table>
    </div>
  );
}
