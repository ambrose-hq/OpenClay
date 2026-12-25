import { useEffect, useMemo, useRef, useState } from "react";
import api from "../lib/api";
import {
  MOST_FILTERS,
  describe,
  describeSort,
  isActive,
  numbersIn,
  plainly,
  rulesFor,
  same,
  skipped,
  targets,
  toFilter,
} from "../lib/filters";
import styles from "./Filters.module.css";

const TYPES = { number: "number", date: "date" };

/** Choose a field or column, then a rule, then a value. */
function FilterForm({ table, add, cancel }) {
  const all = targets(table);
  const [key, setKey] = useState(all[0].key);
  const [op, setOp] = useState(0);
  const [value, setValue] = useState("");
  const target = all.find((t) => t.key === key) || all[0];
  const rules = useMemo(
    () => rulesFor(target, table.rows),
    [target.key, target.type, table.rows],
  );
  const warning = useMemo(
    () =>
      target.field === undefined
        ? ""
        : skipped(numbersIn(table.rows, target.field)),
    [target.key, table.rows],
  );
  const rule = rules[op] || rules[0];
  const group = (label, items) =>
    items.length > 0 && (
      <optgroup label={label}>
        {items.map((t) => (
          <option key={t.key} value={t.key}>
            {t.label}
          </option>
        ))}
      </optgroup>
    );
  return (
    <form
      className={styles.form}
      onSubmit={(e) => {
        e.preventDefault();
        const filter = toFilter(target, rule, value);
        if (filter) add(filter);
      }}
    >
      <label>
        Column
        <select
          autoFocus
          value={target.key}
          onChange={(e) => {
            setKey(e.target.value);
            setOp(0);
            setValue("");
          }}
        >
          {group(
            "Imported fields",
            all.filter((t) => t.field !== undefined),
          )}
          {group(
            "Columns",
            all.filter((t) => t.field === undefined),
          )}
        </select>
      </label>
      <label>
        Rule
        <select
          value={rules.indexOf(rule)}
          onChange={(e) => {
            const next = rules[+e.target.value];
            if (next.input !== rule.input) setValue("");
            setOp(+e.target.value);
          }}
        >
          {rules.map((r, i) => (
            <option key={r.label} value={i}>
              {r.label}
            </option>
          ))}
        </select>
      </label>
      {rule.input && (
        <label>
          Value
          <input
            key={rule.input}
            required
            type={TYPES[rule.input] || "text"}
            step={rule.input === "number" ? "any" : undefined}
            max={rule.input === "date" ? "9999-12-31" : undefined}
            // A space alone is no value.
            pattern={TYPES[rule.input] ? undefined : ".*\\S.*"}
            maxLength={TYPES[rule.input] ? undefined : 2000}
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
        </label>
      )}
      <div className={styles.buttons}>
        <button className="primary">Add</button>
        <button type="button" onClick={cancel}>
          Cancel
        </button>
      </div>
      {(rule.note || warning) && (
        <p>{[rule.note, warning].filter(Boolean).join(" ")}</p>
      )}
    </form>
  );
}

function NameForm({ field, title, name = "", action, save, cancel }) {
  const [text, setText] = useState(name);
  return (
    <form
      className={styles.form}
      onSubmit={(e) => {
        e.preventDefault();
        save(text.trim());
      }}
    >
      <label>
        {title}
        <input
          ref={field}
          autoFocus
          required
          pattern=".*\S.*"
          maxLength={120}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <div className={styles.buttons}>
        <button className="primary">{action}</button>
        <button type="button" onClick={cancel}>
          Cancel
        </button>
      </div>
      <p>Everyone in this workspace can use, change and delete this view.</p>
    </form>
  );
}

/**
 * Filters, the order and the saved views of a table. The page keeps `query`,
 * what is asked for now, and `view`, the saved view it started from.
 */
export default function Filters({
  act,
  table,
  rows,
  tableId,
  query,
  change,
  view,
  open,
  views,
  loadViews,
  said,
  say,
  running,
}) {
  const path = `/v1/tables/${tableId}/views`;
  const [panel, setPanel] = useState("");
  const adder = useRef(null),
    chooser = useRef(null),
    field = useRef(null),
    here = useRef(true);
  const { filters, sort } = query;
  const changed = view && !same(view.query, query);
  // Only the first key puts them at the end, and only of the rows listed.
  const unread = useMemo(() => {
    const [key] = sort;
    if (!key?.numeric || key.field == null) return 0;
    const { numbers, others } = numbersIn(rows, key.field);
    return numbers ? others : 0;
  }, [sort, rows]);
  useEffect(() => {
    here.current = true;
    loadViews().catch(
      () => here.current && say("The saved views could not be loaded."),
    );
    return () => {
      here.current = false;
    };
  }, []);

  // The button that was used is gone, or was switched off while the page saved.
  const focus = (ref) => setTimeout(() => ref.current?.focus());
  const toggle = (name) => {
    say("");
    setPanel(panel === name ? "" : name);
  };
  function close(ref) {
    say("");
    setPanel("");
    focus(ref);
  }
  const update = (next) => {
    say("");
    change({ ...query, ...next });
  };
  /** Open what was saved, unless another table was chosen meanwhile. */
  function show(next, asked, words) {
    if (!here.current) return;
    open(next, asked);
    say(words);
  }
  /** The opened view as it is now, because someone else can change it. */
  const latest = async () =>
    (await loadViews()).find((v) => v.id === view.id) || view;
  /** Save, rename or delete a view, then show the list as it is now. */
  const store = (work) => {
    let saved = false;
    return act(async () => {
      say("");
      try {
        await work();
        setPanel("");
      } catch (e) {
        if (e.message !== "Unknown view") throw new Error(plainly(e.message));
        setPanel("");
        if (changed)
          show(
            null,
            query,
            `Someone deleted “${view.name}”. Your filters and order are still here, so you can save them as a new view.`,
          );
        else
          show(
            null,
            undefined,
            `Someone deleted “${view.name}”. These are all the rows.`,
          );
      }
      saved = true;
      await loadViews();
      // A name that was refused can be changed right away.
    }).then(() => focus(!saved && field.current ? field : chooser));
  };

  return (
    <section className={styles.bar} aria-label="Filters and views">
      <div className={styles.row}>
        <label className={styles.view}>
          View
          <select
            ref={chooser}
            value={view?.id ?? ""}
            onChange={(e) => {
              setPanel("");
              say("");
              open(views.find((v) => v.id === +e.target.value) || null);
            }}
          >
            <option value="">All rows</option>
            {views.map((v) => (
              <option key={v.id} value={v.id}>
                {v.name}
              </option>
            ))}
          </select>
        </label>
        <button
          ref={adder}
          type="button"
          aria-expanded={panel === "filter"}
          disabled={filters.length >= MOST_FILTERS}
          onClick={() => toggle("filter")}
        >
          Add filter
        </button>
        {changed && (
          <button
            type="button"
            onClick={() =>
              store(async () => {
                const now = await latest();
                if (!same(now.query, view.query))
                  throw new Error(
                    `Someone changed “${now.name}” after you opened it. Save yours as a new view. To see theirs, choose All rows and then the view again.`,
                  );
                const saved = await api(
                  `${path}/${view.id}`,
                  { name: now.name, query },
                  "PUT",
                );
                show({ ...saved, query }, query, `“${saved.name}” is saved.`);
              })
            }
          >
            Save changes
          </button>
        )}
        {isActive(query) && (!view || changed) && (
          <button
            type="button"
            aria-expanded={panel === "save"}
            onClick={() => toggle("save")}
          >
            Save as a view
          </button>
        )}
        {view && (
          <>
            <button
              type="button"
              aria-expanded={panel === "rename"}
              onClick={() => toggle("rename")}
            >
              Rename view
            </button>
            <button
              type="button"
              aria-expanded={panel === "delete"}
              onClick={() => toggle("delete")}
            >
              Delete view
            </button>
          </>
        )}
      </div>
      {panel === "filter" && (
        <FilterForm
          table={table}
          add={(filter) => {
            // The last filter switches its own button off.
            close(filters.length + 1 < MOST_FILTERS ? adder : chooser);
            update({ filters: [...filters, filter] });
          }}
          cancel={() => close(adder)}
        />
      )}
      {panel === "save" && (
        <NameForm
          field={field}
          title="Name of the view"
          action="Save view"
          cancel={() => close(chooser)}
          save={(name) =>
            store(async () => {
              const saved = await api(path, { name, query });
              show({ ...saved, query }, query, `“${saved.name}” is saved.`);
            })
          }
        />
      )}
      {panel === "rename" && view && (
        <NameForm
          key={view.id}
          field={field}
          title="New name of the view"
          name={view.name}
          action="Rename"
          cancel={() => close(chooser)}
          save={(name) =>
            store(async () => {
              // A rename keeps what someone else changed.
              const saved = await api(
                `${path}/${view.id}`,
                { name, query: (await latest()).query },
                "PUT",
              );
              show(
                { ...view, name: saved.name },
                query,
                `The view is now called “${saved.name}”.`,
              );
            })
          }
        />
      )}
      {panel === "delete" && view && (
        <div className={styles.sure}>
          <p>
            Delete “{view.name}” for everyone in this workspace? The rows and
            answers stay.
          </p>
          <div className={styles.buttons}>
            <button
              type="button"
              className={styles.danger}
              onClick={() =>
                store(async () => {
                  await api(`${path}/${view.id}`, null, "DELETE");
                  show(null, undefined, `“${view.name}” is deleted.`);
                })
              }
            >
              Delete view for good
            </button>
            {/* Focused, so holding Enter on "Delete view" cannot delete it. */}
            <button autoFocus type="button" onClick={() => close(chooser)}>
              Keep it
            </button>
          </div>
        </div>
      )}
      {isActive(query) && (
        <ul className={styles.chips}>
          {filters.map((filter, i) => {
            const words = describe(filter, table);
            return (
              <li key={i + words}>
                <span title={words}>{words}</span>
                <button
                  type="button"
                  aria-label={`Remove the filter ${words}`}
                  onClick={() => {
                    update({ filters: filters.filter((f) => f !== filter) });
                    focus(adder);
                  }}
                >
                  ×
                </button>
              </li>
            );
          })}
          {sort.length > 0 && (
            <li>
              <span>Sorted by {describeSort(sort, table)}</span>
              <button
                type="button"
                aria-label="Remove the order"
                onClick={() => {
                  update({ sort: [] });
                  focus(adder);
                }}
              >
                ×
              </button>
            </li>
          )}
        </ul>
      )}
      {(filters.length > 1 || unread > 0) && (
        <p className={styles.quiet}>
          {filters.length > 1 && "Rows must match all of these filters. "}
          {filters.length >= MOST_FILTERS &&
            `${MOST_FILTERS} filters is the most you can use. `}
          {unread > 0 &&
            `${unread.toLocaleString("en-US")} ${unread === 1 ? "value is not a plain number, so it comes" : "values are not plain numbers, so they come"} last.`}
        </p>
      )}
      {running && isActive(query) && (
        <p className={styles.quiet}>
          A run is changing answers. The table shows them when it ends, so until
          then some rows may not seem to match.
        </p>
      )}
      <p role="status" className={styles.quiet}>
        {said}
      </p>
    </section>
  );
}

/** In place of the table when a filter leaves nothing, or could not be used. */
export function Nothing({ problem, retry, clear }) {
  return (
    <div className={styles.nothing}>
      <p role={problem ? "alert" : undefined}>
        {problem || "No rows match these filters."}
      </p>
      <div className={styles.buttons}>
        <button type="button" onClick={clear}>
          Clear filters
        </button>
        {problem && (
          <button type="button" onClick={retry}>
            Try again
          </button>
        )}
      </div>
    </div>
  );
}
