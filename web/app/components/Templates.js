import { useEffect, useRef, useState } from "react";
import api from "../lib/api";
import { asks, fieldLabel, firstField, grouped, taken } from "../lib/templates";
import { describe } from "../lib/tools";
import styles from "./Templates.module.css";

/** Look through ready-made columns and add a set of them to this table. */
export default function Templates({ act, table, tableId, added }) {
  const [templates, setTemplates] = useState();
  const [open, setOpen] = useState();
  const heading = useRef(null),
    last = useRef(null),
    card = useRef(null);
  useEffect(() => {
    act(async () => setTemplates(await api("/v1/templates?limit=500")));
  }, []);
  // Start at the top of what just opened, or back where the person was.
  useEffect(() => {
    if (open) {
      heading.current.focus();
      window.scrollTo(0, 0);
    } else card.current?.focus();
  }, [open]);

  if (open)
    return (
      <Template
        key={open.id}
        heading={heading}
        template={open}
        table={table}
        back={() => setOpen()}
        add={(body) =>
          act(async () => {
            await api(`/v1/tables/${tableId}/templates/${open.id}`, body);
            await added();
          })
        }
      />
    );
  return (
    <section>
      <h2>Templates</h2>
      <p className={styles.about}>
        Ready-made columns for common questions. Adding one is free. Nothing is
        spent until you start a run.
      </p>
      {templates &&
        grouped(templates).map(([group, list]) => (
          <div key={group} className={styles.group}>
            <h3>{group}</h3>
            <ul className={styles.cards}>
              {list.map((t) => (
                <li key={t.id}>
                  <button
                    ref={t.id === last.current ? card : null}
                    onClick={() => {
                      last.current = t.id;
                      setOpen(t);
                    }}
                  >
                    <b>{t.title}</b>
                    <small>{t.about}</small>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ))}
    </section>
  );
}

function Template({ template, table, heading, back, add }) {
  const { title, about, columns, fields } = template;
  const clash = taken(template, table);
  const written = columns.filter((c) => c.source === "ai");
  const count = `${columns.length} ${columns.length === 1 ? "column" : "columns"}`;

  function submit(e) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const read = (kind, names) =>
      Object.fromEntries(names.map((n) => [n, form.get(`${kind} ${n}`)]));
    add({
      mapping: read("field", fields),
      instructions: read(
        "text",
        written.map((c) => c.name),
      ),
    });
  }

  return (
    <section>
      <button className={styles.back} onClick={back}>
        All templates
      </button>
      <h2 ref={heading} tabIndex={-1} className={styles.title}>
        {title}
      </h2>
      <p className={styles.about}>{about}</p>
      <div className={styles.split}>
        <div>
          <h3>It adds {count}</h3>
          <ul className={styles.columns}>
            {columns.map((c) => (
              <li key={c.name}>
                <b>{c.name}</b>
                <small>{describe(c)}</small>
                <p>{asks(c, columns)}</p>
              </li>
            ))}
          </ul>
        </div>
        <form className={styles.form} onSubmit={submit}>
          <h3>Add it to {table.name}</h3>
          {clash.length ? (
            <p>
              This table already has {new Intl.ListFormat("en").format(clash)},
              so this template can’t be added here.
            </p>
          ) : (
            <>
              {fields.map((field) => (
                <label key={field}>
                  {fieldLabel(field)}
                  <select
                    name={"field " + field}
                    defaultValue={firstField(field, table)}
                  >
                    {table.fields.map((f) => (
                      <option key={f}>{f}</option>
                    ))}
                  </select>
                </label>
              ))}
              {written.map((c) => (
                <label key={c.name}>
                  What should the AI do for {c.name}?
                  <textarea
                    name={"text " + c.name}
                    required
                    rows={6}
                    maxLength={4000}
                    defaultValue={c.definition.instruction}
                  />
                  <small>
                    Change this to suit your company. Keep the names in curly
                    brackets, because they stand for each row’s answer.
                  </small>
                </label>
              ))}
              <p>
                Adding it is free. When you start a run, it uses your AI model
                and web search keys.
              </p>
              <button>Add {count}</button>
            </>
          )}
        </form>
      </div>
    </section>
  );
}
