import { useEffect, useLayoutEffect, useRef, useState } from "react";
import api from "../lib/api";
import { heading } from "../lib/format";
import { describe } from "../lib/tools";
import { layout, onlyWhen, starts } from "../lib/workflow";
import styles from "./Workflow.module.css";

const list = (names) => names.map(heading).join(", ");

/** A table's columns as connected steps, from the rows to the last answer. */
export default function Workflow({ act, table, tableId, columns, open }) {
  const [triggers, setTriggers] = useState([]);
  const [lines, setLines] = useState([]);
  const [size, setSize] = useState([0, 0]);
  const [near, setNear] = useState(null);
  const board = useRef(null);
  const { levels, links } = layout(columns);

  useEffect(() => {
    const base = "/v1/tables/" + tableId;
    act(async () => {
      const [automatic, schedule] = await Promise.all([
        api(base + "/auto-run"),
        api(base + "/schedule").catch((error) => {
          if (error.message !== "Unknown schedule") throw error;
          return null;
        }),
      ]);
      setTriggers(starts(automatic, schedule, columns));
    });
  }, [columns]);

  // The lines follow the cards, wherever their text and the screen put them.
  useLayoutEffect(() => {
    const box = board.current;
    function draw() {
      const card = (id) => box.querySelector(`[data-step="${id}"]`);
      const edge = (element, right) => [
        element.offsetLeft + (right ? element.offsetWidth : 0),
        element.offsetTop + element.offsetHeight / 2,
      ];
      setLines(
        links.map((link) => {
          let [x, y] = edge(card(link.from), true);
          let path = `M${x} ${y}`;
          for (const id of [...link.through, link.to]) {
            const [x2, y2] = edge(card(id), false);
            const half = (x + x2) / 2;
            path += `C${half} ${y} ${half} ${y2} ${x2} ${y2}`;
            [x, y] = edge(card(id), true);
            if (id !== link.to) path += `H${x}`;
          }
          return { ...link, path };
        }),
      );
      setSize([box.scrollWidth, box.scrollHeight]);
    }
    draw();
    const watch = new ResizeObserver(draw);
    watch.observe(box);
    return () => watch.disconnect();
  }, [columns, triggers]);

  if (!columns.length)
    return (
      <p className={styles.note}>
        Add a column, and the steps of this table’s research appear here.
      </p>
    );
  const touches = (line) => near === line.from || near === line.to;
  return (
    <>
      <p className={styles.note}>
        Each step starts when the ones before it are done. Steps in the same
        column of this picture run side by side. Choose a step to change it.
      </p>
      <div className={styles.scroll}>
        <ol className={styles.board} ref={board}>
          <li>
            <div className={styles.start} data-step="rows">
              <strong>
                {table.rows.length} {table.rows.length === 1 ? "row" : "rows"}
              </strong>
              <small>{list(table.fields)}</small>
              {triggers.length ? (
                triggers.map((t) => <small key={t}>{t}</small>)
              ) : (
                <small>Starts when you start a run.</small>
              )}
            </div>
          </li>
          {levels.map((steps, i) => (
            <li key={i}>
              {steps.map(({ id, gap, column, fields, after }) => {
                if (gap)
                  return (
                    <span key={id} className={styles.gap} data-step={id} />
                  );
                const when = onlyWhen(column.run_if);
                const uses = [
                  ...after.filter((a) => !a.condition).map((a) => a.name),
                  ...fields,
                ];
                return (
                  <button
                    key={column.id}
                    type="button"
                    className={styles.step}
                    data-step={column.id}
                    onClick={() => open(column.id)}
                    onPointerEnter={() => setNear(column.id)}
                    onPointerLeave={() => setNear(null)}
                    onFocus={() => setNear(column.id)}
                    onBlur={() => setNear(null)}
                  >
                    {when && (
                      <span className={styles.when}>Only when {when}</span>
                    )}
                    <strong>{heading(column.name)}</strong>
                    <small>{describe(column)}</small>
                    {!!uses.length && <small>Uses {list(uses)}</small>}
                    {!!column.segments.length && (
                      <small>Different for {column.segments.join(", ")}</small>
                    )}
                    {column.hidden && <small>Hidden in the grid</small>}
                  </button>
                );
              })}
            </li>
          ))}
          <svg width={size[0]} height={size[1]} aria-hidden="true">
            {lines.map((line) => (
              <path
                key={line.from + " " + line.to}
                d={line.path}
                data-condition={line.condition}
                data-near={touches(line) || undefined}
              />
            ))}
          </svg>
        </ol>
      </div>
      {lines.some((line) => line.condition) && (
        <p className={`${styles.note} ${styles.key}`}>
          A dashed line only decides whether the next step runs.
        </p>
      )}
    </>
  );
}
