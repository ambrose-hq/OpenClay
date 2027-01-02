import { useState } from "react";
import {
  contactColumn,
  contactWarnings,
  firstPlace,
  MOST_PEOPLE,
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

const PLACES = [
  ["web", "The web"],
  ["hunter", "Hunter"],
  ["apollo", "Apollo"],
  ["both", "Hunter, then Apollo where Hunter finds nobody"],
];

/** Find who has a job at each company, on the web or with a work email. */
export default function FindPeople({ act, table, tableId, added, open }) {
  const services = useServices(open, true);
  // The form as it was sent, while it is not clear whether it was added.
  const { sent, keep, forget, show } = useUnfinished("person " + tableId);
  const [form, setForm] = useState(
    () =>
      sent ?? {
        title: "",
        input_field: siteField(table),
        checker: true,
        limit: 1,
        verify_emails: false,
        mobile_numbers: false,
      },
  );
  // It follows the saved keys until the person picks a place.
  const from = form.from ?? firstPlace(services);
  const web = from === "web";
  const [latest, setLatest] = useState();
  // The suggestion follows the job title until the person writes a name.
  const name = form.name ?? titleName(form.title, latest ?? table);
  const text = (field) => ({
    disabled: !!sent,
    value: form[field],
    onChange: (e) => setForm({ ...form, [field]: e.target.value }),
  });
  const tick = (field) => ({
    type: "checkbox",
    disabled: !!sent,
    checked: form[field],
    onChange: (e) => setForm({ ...form, [field]: e.target.checked }),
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
      const asked = { ...form, name, from };
      keep(asked);
      try {
        await addColumn(
          tableId,
          web ? "research" : "contacts",
          web ? personColumn(asked) : contactColumn(asked),
          !!sent,
        );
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
        <fieldset>
          <legend>Where should it look?</legend>
          {PLACES.map(([place, label]) => (
            <label key={place}>
              <input
                type="radio"
                name="place"
                disabled={!!sent}
                checked={from === place}
                onChange={() => setForm({ ...form, from: place })}
              />
              {label}
            </label>
          ))}
        </fieldset>
        {web ? (
          <>
            <p>
              It asks the web who has the job now, and keeps the page and the
              exact quote behind every name.
            </p>
            <p>
              You get one name for each company, and no email address. Not every
              company names this person online, so some rows stay blank. Pages
              can be old, so check the proof before you write to someone.
            </p>
          </>
        ) : (
          <>
            <p>
              You get names, job titles and work emails from the service’s own
              data, without a page or a quote. Rows where it knows nobody with
              this job title stay blank.
            </p>
            <p>
              On the Email page you can then write to the first person in each
              row.
            </p>
          </>
        )}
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
        {!web && (
          <label>
            Most people per company
            <select {...text("limit")}>
              {Array.from({ length: MOST_PEOPLE }, (_, i) => (
                <option key={i}>{i + 1}</option>
              ))}
            </select>
          </label>
        )}
        <fieldset>
          {web ? (
            <label>
              <input {...tick("checker")} />
              Check the proof with a second model
            </label>
          ) : (
            <>
              <label>
                <input {...tick("verify_emails")} />
                Check each email address with Reoon
              </label>
              <label>
                <input {...tick("mobile_numbers")} />
                Also find mobile numbers with FullEnrich
              </label>
            </>
          )}
        </fieldset>
        <Services
          {...services}
          warnings={
            web
              ? personWarnings(services)
              : contactWarnings(services, { ...form, from })
          }
        />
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
