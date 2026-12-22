import { useState } from "react";
import { money, show } from "../lib/format";

export default function Scenario({ result, change }) {
  const { name, summary: s, rows, status, spec } = result;
  const [segment, setSegment] = useState("");
  const [filter, setFilter] = useState("dropped");
  const [limit, setLimit] = useState(30);
  const changed = rows.filter((r) => r.change === filter);
  return (
    <article>
      <h3>
        {name} · {status}
      </h3>
      <p>
        {spec.formula || spec.prompt}{" "}
        {Object.keys(result.params).length > 0 && show(result.params)}
      </p>
      <strong>
        Qualified {s.before} → {s.after} of {s.total}
      </strong>
      <p>
        {s.kept} kept · {s.new} new · {s.dropped} dropped · {s.refresh} need
        research
      </p>
      <p>
        {s.reused_pct}% reused · Formula {money(s.formula_cost)} · Replay{" "}
        {money(s.replay_cost)} · Refresh {money(s.refresh_cost)} · Estimated
        remaining {money(s.refresh_estimate)}
      </p>
      {status === "draft" ? (
        s.refresh ? (
          <button onClick={() => change("refresh")}>
            Refresh missing facts
          </button>
        ) : (
          <>
            <label>
              Segment
              <input
                value={segment}
                placeholder="All rows"
                onChange={(e) => setSegment(e.target.value)}
              />
            </label>
            {!segment && s.replaced_segments?.map(({ segment, rows }) => (
              <p key={segment}>
                Apply to all also replaces the rule for {segment} ({rows}{" "}
                {rows === 1 ? "row" : "rows"}).
              </p>
            ))}
            <button onClick={() => change("apply", segment)}>
              Apply {segment || "to all"}
            </button>
          </>
        )
      ) : (
        <button onClick={() => change("undo")}>Undo</button>
      )}
      <hr />
      <label>
        Show
        <select
          value={filter}
          onChange={(e) => {
            setFilter(e.target.value);
            setLimit(30);
          }}
        >
          {["dropped", "new", "refresh", "kept", "out"].map((k) => (
            <option key={k}>{k}</option>
          ))}
        </select>
      </label>
      {changed.slice(0, limit).map((r) => (
        <p key={r.row_id}>
          <strong>{r.key}</strong> · {r.criterion} · {show(r.facts)} ·{" "}
          {r.before_rule && "Current rule: " + r.before_rule + " · "}
          {r.missing.length
            ? "Missing " + r.missing.join(", ")
            : show(r.before) + " → " + show(r.after)}
        </p>
      ))}
      {changed.length > limit && (
        <button onClick={() => setLimit(limit + 30)}>Show more</button>
      )}
    </article>
  );
}
