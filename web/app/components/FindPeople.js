import { useState } from "react";
import {
  nameProblem,
  personColumn,
  personWarnings,
  siteField,
  titleName,
  titleProblem,
} from "../lib/people";
import styles from "./AiColumn.module.css";
import {
  addColumn,
  Lost,
  newest,
  refuse,
  Services,
  useServices,
  useUnfinished,
} from "./CheckEmails";

/** Ask the web who has a job at each company. */
export default function FindPeople({ act, table, tableId, added, open }) {
  const services = useServices(open, true);
  // The form as it was sent, while it is not clear whether it was added.
  const { sent, keep, forget, show } = useUnfinished("person " + tableId);
  const [form, setForm] = useState(
    () => sent ?? { title: "", input_field: siteField(table), checker: true },
  );
  const [latest, setLatest] = useState();
  // The suggestion follows the job title until the person writes a name.
  const name = form.name ?? titleName(form.title, latest ?? table);
  const text = (field) => ({
    disabled: !!sent,
    value: form[field],
    onChange: (e) => setForm({ ...form, [field]: e.target.value }),
  });

  function add(e) {
    e.preventDefault();
    act(async () => {
      if (!sent) {
        refuse(titleProblem(form.title));
        const names = await newest(table, tableId);
        setLatest(names);
        refuse(nameProblem(name, names));
      }
      const asked = { ...form, name };
      keep(asked);
      try {
        await addColumn(tableId, "research", personColumn(asked), !!sent);
      } catch (error) {
        if (!error.lost) forget();
        show();
        throw error;
      }
      forget();
      await added();
    });
  }

  return (
    <div className={styles.split}>
      <form className={styles.form} onSubmit={add}>
        <h2>Find a person at each company</h2>
        <p>
          It asks the web who has the job now, and keeps the page and the exact
          quote behind every name.
        </p>
        <p>
          You get one name for each company, and no email address. Not every
          company names this person online, so some rows stay blank. Pages can
          be old, so check the proof before you write to someone.
        </p>
        <p>For founders or sales leads, Templates has ready-made columns.</p>
        <label>
          Job title
          <input required placeholder="Head of Sales" {...text("title")} />
        </label>
        <label>
          The company’s website is in
          <select {...text("input_field")}>
            {table.fields.map((f) => (
              <option key={f}>{f}</option>
            ))}
          </select>
        </label>
        <label>
          Column name
          <input
            maxLength={63}
            placeholder="head_of_sales"
            {...text("name")}
            // An empty job title is the first thing to say, not the name it lacks.
            required={!titleProblem(form.title)}
            value={name}
          />
        </label>
        <fieldset>
          <label>
            <input
              type="checkbox"
              disabled={!!sent}
              checked={form.checker}
              onChange={(e) => setForm({ ...form, checker: e.target.checked })}
            />
            Check the proof with a second model
          </label>
        </fieldset>
        <Services {...services} warnings={personWarnings(services)} />
        {sent && <Lost name={name} />}
        <div className={styles.actions}>
          <button className="primary">
            {sent ? "Try again" : "Add column"}
          </button>
        </div>
      </form>
    </div>
  );
}
