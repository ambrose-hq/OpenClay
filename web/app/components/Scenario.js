import { useState } from "react";
import { money, show } from "../lib/format";
import {
  optionText,
  thresholdName,
  tippingText,
  unansweredText,
} from "../lib/simulate";
import styles from "./Scenario.module.css";

const GROUPS = [
  ["new", "Joining"],
  ["dropped", "Dropping out"],
  ["refresh", "Needs research"],
  ["kept", "Staying"],
  ["out", "Not qualified"],
];

export default function Scenario({ result, change, tryOption }) {
  const { name, summary: s, rows, status, spec } = result;
  const [segment, setSegment] = useState("");
  const [filter, setFilter] = useState(
    () => GROUPS.find(([key]) => s[key])?.[0] || "kept",
  );
  const [limit, setLimit] = useState(30);
  const listed = rows.filter((r) => r.change === filter);
  const draft = status === "draft";
  const options = (draft && s.options) || [];
  const points = s.tipping_points || [];
  const spent = Number(s.replay_cost) + Number(s.refresh_cost);
  return (
    <article className={styles.scenario}>
      <header className={styles.title}>
        <h3>{name}</h3>
        <span className={styles.status}>{status}</span>
      </header>
      <p className={styles.rule}>
        {spec.formula || spec.prompt}
        {Object.entries(result.params).map(([key, value]) => (
          <span key={key}>
            {key} = {show(value)}
          </span>
        ))}
      </p>

      <p className={styles.headline}>
        <strong>{s.after.toLocaleString()}</strong> of{" "}
        {s.total.toLocaleString()} qualify
        <span>
          {s.after === s.before
            ? "same number as now"
            : `${s.before.toLocaleString()} now`}
        </span>
      </p>
      <p className={styles.cost}>
        {s.reused_pct}% of facts reused · {money(spent)} spent on this preview
        {s.refresh > 0 &&
          ` · about ${money(s.refresh_estimate)} to research the rest`}
      </p>
      {s.unanswered > 0 && (
        <p className={styles.cost}>{unansweredText(s.unanswered)}</p>
      )}

      {!!options.length && (
        <section className={styles.panel} aria-label="Ways to reach your target">
          <h4>
            {s.target_count - s.after} short of your target of {s.target_count}
          </h4>
          <ul>
            {options.map((option, i) => (
              <li key={i}>
                <span>{optionText(option, s.target_count)}</span>
                <span className={styles.price}>
                  {option.cost == null
                    ? "price depends on the pages found"
                    : option.kind === "accept"
                      ? ""
                      : money(option.cost)}
                </span>
                {option.kind === "threshold" && (
                  <button type="button" onClick={() => tryOption(option)}>
                    Try it
                  </button>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      {s.target_count && s.after >= s.target_count ? (
        <p className={styles.reached}>
          Reaches your target of {s.target_count}.
        </p>
      ) : null}

      {!!points.length && (
        <section className={styles.panel} aria-label="Tipping points">
          <h4>How close are your limits?</h4>
          <ul>
            {points.map((t, i) => (
              <li key={i}>
                <span>
                  <strong>{thresholdName(t)}</strong> (now {show(t.current)}){" "}
                  {tippingText(t)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {draft ? (
        s.refresh ? (
          <button className={styles.primary} onClick={() => change("refresh")}>
            Research missing facts
          </button>
        ) : (
          <div className={styles.apply}>
            <label>
              Apply to segment
              <input
                value={segment}
                placeholder="All rows"
                onChange={(e) => setSegment(e.target.value)}
              />
            </label>
            <button
              className={styles.primary}
              onClick={() => change("apply", segment)}
            >
              Apply {segment ? "to " + segment : "to all rows"}
            </button>
            {!segment &&
              s.replaced_segments?.map(({ segment, rows }) => (
                <p key={segment}>
                  This also replaces the rule for {segment} ({rows}{" "}
                  {rows === 1 ? "row" : "rows"}).
                </p>
              ))}
          </div>
        )
      ) : (
        <button onClick={() => change("undo")}>Undo</button>
      )}

      <div className={styles.groups} role="group" aria-label="Accounts to show">
        {GROUPS.map(([key, label]) => (
          <button
            type="button"
            key={key}
            data-group={key}
            aria-pressed={filter === key}
            disabled={!s[key]}
            onClick={() => {
              setFilter(key);
              setLimit(30);
            }}
          >
            {label} {s[key] || 0}
          </button>
        ))}
      </div>
      <ul className={styles.rows} data-group={filter}>
        {listed.slice(0, limit).map((r) => (
          <li key={r.row_id}>
            <strong>{r.key}</strong>
            <span>
              {Object.entries(r.facts)
                .map(([key, value]) => `${key}: ${show(value)}`)
                .join(" · ")}
            </span>
            {r.before_rule && r.before_rule !== "default" && (
              <span>Current rule: {r.before_rule}</span>
            )}
            {!!r.missing.length && (
              <span>Missing: {r.missing.join(", ")}</span>
            )}
            {r.unanswered?.length > 0 && (
              <span>No answer for: {r.unanswered.join(", ")}</span>
            )}
          </li>
        ))}
      </ul>
      {listed.length > limit && (
        <button onClick={() => setLimit(limit + 30)}>
          Show more ({listed.length - limit} left)
        </button>
      )}
    </article>
  );
}
