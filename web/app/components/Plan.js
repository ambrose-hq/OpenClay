import { useEffect, useMemo, useRef, useState } from "react";
import api from "../lib/api";
import { plainly } from "../lib/filters";
import {
  FACTS,
  addLine,
  build,
  checkPlan,
  elsewhere,
  fieldReader,
  fromSuggestion,
  missingCheckers,
  removeLine,
  replaceLine,
  savePlan,
  savedTry,
  updateLine,
} from "../lib/plan";
import { providerName } from "../lib/providers";
import { call, localMode } from "../session";
import styles from "./Plan.module.css";

const COUNTS = [
  ["yes", "Must be yes"],
  ["no", "Must be no"],
  ["show", "Just show it"],
];
const suggestion = (goal) => api("/v1/builder/preview", { goal });

/** What the lines cost, without a price: only "Start run" can work that out. */
function costs({ free, paid, lines: all }) {
  const lines = (n) => n + (n === 1 ? " line" : " lines");
  if (!paid) return "Every line is free.";
  const rest = free && ` and ${lines(free)} ${free === 1 ? "is" : "are"} free`;
  return `${lines(paid)} ${paid === 1 ? "costs" : "cost"} money${rest || ""}, so each company gets up to ${paid} paid ${paid === 1 ? "question" : "questions"}. ${all.some((l) => l.paid && l.order?.length > 1) ? "A question that asks several services can cost more than once. " : ""}“Start run” shows the price before anything is spent, or says that it is not known.`;
}

/** Where a person says who they are looking for. */
export function Goal({ goal, change, children }) {
  return (
    <div className={styles.goal}>
      <label>
        <b>What are you looking for?</b>
        <textarea
          rows={2}
          maxLength={800}
          value={goal}
          placeholder="Companies that sell to hospitals and have 50 to 200 employees"
          onChange={(e) => change(e.target.value)}
        />
      </label>
      {children}
    </div>
  );
}

/** One thing to find out. */
function Line({ line, number, fields, change, remove, split }) {
  const [typed, setTyped] = useState(null);
  const fact = FACTS[line.kind];
  const id = "line-" + line.id;
  const text = (key) => ({
    value: line[key],
    onChange: (e) => change({ [key]: e.target.value }),
  });
  const about = [...line.notes, ...line.problems];
  const others = elsewhere(line);
  return (
    <li
      id={id}
      role="group"
      aria-labelledby={id + "-title"}
      aria-describedby={about.length ? id + "-about" : undefined}
    >
      <div className={styles.head}>
        <h3 id={id + "-title"}>
          {number}. {line.title}
        </h3>
        <small>{line.paid ? "Costs money" : "Free"}</small>
        <button type="button" onClick={remove}>
          Remove<span className={styles.unseen}> line {number}</span>
        </button>
      </div>
      <div className={styles.fields}>
        {!fact && (
          <label className={styles.whole}>
            Question
            <textarea
              rows={2}
              placeholder="Does this company sell to hospitals?"
              {...text("question")}
            />
          </label>
        )}
        {fact && (
          <label>
            Where to look
            <select
              value={line.place}
              onChange={(e) => change({ where: e.target.value })}
            >
              {line.places.map((place) => (
                <option
                  key={place.id}
                  value={place.id}
                  disabled={!!place.off && place.id !== line.place}
                >
                  {place.label}
                </option>
              ))}
            </select>
          </label>
        )}
        {fact && line.place === "file" && (
          <label>
            Field
            <select
              value={line.field}
              onChange={(e) => change({ where: "file", field: e.target.value })}
            >
              <option value="" disabled>
                Choose a field
              </option>
              {fields.map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          </label>
        )}
        {fact?.type === "number" && (
          <>
            <label>
              At least
              <input type="number" step="any" min="0" {...text("low")} />
            </label>
            <label>
              At most
              <input type="number" step="any" min="0" {...text("high")} />
            </label>
          </>
        )}
        {!fact && (
          <label>
            How it counts
            <select {...text("count")}>
              {!line.count && <option value="">Choose one</option>}
              {COUNTS.map(([value, words]) => (
                <option key={value} value={value}>
                  {words}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          Column name
          <input
            maxLength={63}
            value={typed ?? line.name}
            onChange={(e) => {
              const name = e.target.value.replace(/\s+/g, "_");
              setTyped(name);
              change({ name });
            }}
            // An empty box means the worked out name, once typing is over.
            onBlur={() => setTyped(null)}
          />
        </label>
      </div>
      <div id={id + "-about"} className={styles.about}>
        {fact?.type === "number" && !line.low && !line.high && (
          <p>Without a limit it is only shown, and does not decide who fits.</p>
        )}
        {fact?.type === "string" && <p>This is only shown.</p>}
        {!!line.samples?.length && (
          <p>Values in this field: {line.samples.join(", ")}</p>
        )}
        {line.notes.map((note) => (
          <p key={note}>{note}</p>
        ))}
        {others && <p>{others}</p>}
        {line.problems.map((problem) => (
          <p key={problem} data-problem>
            {problem}
          </p>
        ))}
      </div>
      {line.whole && (
        <button type="button" onClick={split}>
          Ask separate questions instead
        </button>
      )}
    </li>
  );
}

/**
 * Turn a goal into columns that a person has checked. The plan itself lives in
 * the page, so it is still there after a trip to Keys or another table.
 */
export default function Plan({
  act,
  table,
  tableId,
  plan,
  change,
  reload,
  saved,
  openKeys,
  back,
  discard,
}) {
  const [known, setKnown] = useState(null);
  const [trouble, setTrouble] = useState(null);
  const [working, setWorking] = useState(false);
  const title = useRef(null),
    form = useRef(null),
    next = useRef(null),
    saving = useRef(false),
    latest = useRef(plan);
  latest.current = plan;
  const read = useMemo(() => fieldReader(table), [table]);
  const world = known && { ...known, table, read };
  const seen = world && plan.lines && checkPlan(plan, world);

  async function attempt(work) {
    setTrouble(null);
    setWorking(true);
    try {
      await work();
      return true;
    } catch (e) {
      setTrouble({
        text: /^Too many of these/.test(e.message)
          ? "The server is busy. Try again in a moment."
          : plainly(e.message),
        work,
      });
    } finally {
      setWorking(false);
    }
  }
  // Read again on each visit, because a key may have been added since.
  async function load() {
    const [keys, sample, role] = await Promise.all([
      api("/keys"),
      // Any goal does. It says which model the server uses, and saves nothing.
      suggestion("abc"),
      call("/me").then(
        (me) => me.role,
        (error) => {
          if (localMode(error)) return "local";
          throw error;
        },
      ),
    ]);
    const { provider, model } = sample.columns.find((c) => c.provider);
    setKnown({
      keys,
      setup: { provider, model, test_mode: sample.test_mode },
      manage: role !== "member",
    });
  }
  /** Fill in the plan as it is now. A late answer never replaces newer edits. */
  async function suggest() {
    const asked = latest.current;
    const goal = asked.goal.trim();
    const same = (p) =>
      p.id === asked.id && p.lines === asked.lines && p.goal === asked.goal;
    if (goal.length < 3) {
      setTrouble({ text: "Write at least 3 characters first." });
      return change((p) => ({ ...p, lines: p.lines || [] }));
    }
    await attempt(async () => {
      try {
        const reply = await suggestion(goal);
        if (asked.lines && !same(latest.current))
          setTrouble({
            text: "You changed the plan in the meantime, so the suggestion was not used.",
          });
        change((p) =>
          same(p) ? { ...p, ...fromSuggestion(reply), asked: goal } : p,
        );
      } catch (e) {
        // Without a suggestion the person can still write the lines.
        change((p) => (p.lines ? p : { ...p, lines: [] }));
        // The server fails on goals without anything to find out in them.
        if (/^Request failed \(500\)/.test(e.message))
          return setTrouble({
            text: "There is no suggestion for this goal. Say more about the companies, or add the lines yourself.",
          });
        if (e.message !== "Check the employee range") throw e;
        setTrouble({
          text: "The first number of employees is higher than the second. Write it like “50 to 200 employees”, or add the lines yourself.",
        });
      }
    });
  }
  const replace = () =>
    (!plan.lines?.length ||
      confirm("Replace the lines below with a new suggestion?")) &&
    suggest();
  async function begin() {
    if (!(await attempt(load))) return;
    // Not for a goal that is only being typed now.
    if (plan.goal.trim() && !latest.current.lines) await suggest();
  }
  useEffect(() => {
    // An import result just took the focus, so that it is read out first.
    if (document.activeElement === document.body) title.current.focus();
    begin();
  }, []);
  // Adding or removing a line takes the pressed button away or moves it.
  useEffect(() => {
    if (!next.current) return;
    form.current?.querySelector(next.current)?.focus();
    next.current = null;
  }, [plan.lines]);

  const edit = (id, now) => change((p) => updateLine(p, id, now));
  function add(kind, rest) {
    next.current = "li:last-child :is(textarea, select)";
    change((p) => addLine(p, kind, rest));
  }
  // The table can also show later that an earlier try was saved after all. Its
  // names are taken then, so the plan must not stay open and offer new ones.
  const done = savedTry(table, plan.sent);
  useEffect(() => {
    if (done && known && !saving.current)
      act(() => saved(done, known.manage, true));
  }, [!!done, !!known]);
  function save(e) {
    e.preventDefault();
    act(async () => {
      const yaml_text = build(plan, world);
      saving.current = true;
      const { names, earlier } = await savePlan({
        names: JSON.parse(yaml_text).columns.map((c) => c.definition.name),
        sent: plan.sent,
        send: () => api(`/v1/tables/${tableId}/recipe`, { yaml_text }),
        look: reload,
        remember: (names) =>
          change((p) => ({ ...p, sent: [...(p.sent || []), names] })),
        // Only this try. An older one with the same names can still be saved.
        forget: (names) =>
          change((p) => ({ ...p, sent: p.sent.filter((n) => n !== names) })),
      }).catch((error) => {
        saving.current = false;
        throw error;
      });
      await saved(names, known.manage, earlier);
    });
  }
  const { lines = [] } = seen || {};
  const deciding = !!seen?.formula;
  return (
    <section className={styles.plan}>
      <div className={styles.top}>
        <h2 ref={title} tabIndex={-1}>
          Plan the research
        </h2>
        <button type="button" onClick={back}>
          Back to the Grid
        </button>
        <button
          type="button"
          onClick={() =>
            (!plan.lines?.length ||
              confirm("Throw this plan away? Your rows stay as they are.")) &&
            discard()
          }
        >
          Throw away
        </button>
      </div>
      <Goal goal={plan.goal} change={(goal) => change((p) => ({ ...p, goal }))}>
        <p>
          Check that each part of your goal has its own line. Clear questions
          get better answers.
        </p>
        {!!plan.lines?.length &&
          plan.asked &&
          plan.asked !== plan.goal.trim() && (
            <p>
              The lines below are still for “{plan.asked}”. “Suggest a plan”
              replaces them.
            </p>
          )}
        <button
          type="button"
          className={plan.lines?.length ? undefined : "primary"}
          disabled={working || !known || !plan.goal.trim()}
          onClick={replace}
        >
          Suggest a plan
        </button>
      </Goal>
      {trouble && (
        <p role="alert">
          <span>{trouble.text}</span>
          {trouble.work && (
            <button type="button" onClick={known ? replace : begin}>
              Try again
            </button>
          )}
        </p>
      )}
      <p role="status" className={styles.status}>
        {working
          ? "Reading your goal and keys…"
          : known?.setup.test_mode && "Test mode is on. Answers are made up."}
      </p>
      {known && !plan.lines && !working && (
        <button type="button" onClick={() => add("ask")}>
          Add a line
        </button>
      )}
      {seen && (
        <form
          ref={form}
          className={styles.form}
          onSubmit={save}
          // Enter in a box must not agree to the whole plan.
          onKeyDown={(e) =>
            e.key === "Enter" &&
            e.target.tagName === "INPUT" &&
            e.preventDefault()
          }
        >
          <div className={styles.fields}>
            <label>
              Field with the company’s website
              <select
                value={seen.site}
                onChange={(e) => {
                  const site = e.target.value;
                  change((p) => ({ ...p, site }));
                }}
              >
                <option value="">No field has it</option>
                {table.fields.map((name) => (
                  <option key={name}>{name}</option>
                ))}
              </select>
            </label>
            {seen.ai && (
              <>
                <label>
                  AI provider
                  <select
                    value={seen.ai.provider}
                    onChange={(e) => {
                      const provider = e.target.value;
                      change((p) => ({ ...p, ai: { ...p.ai, provider } }));
                    }}
                  >
                    {seen.ai.providers.map((id) => (
                      <option key={id} value={id}>
                        {providerName(id)}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  AI model, as {providerName(seen.ai.provider)} writes it
                  <input
                    maxLength={150}
                    value={plan.ai.model || ""}
                    onChange={(e) => {
                      const model = e.target.value;
                      change((p) => ({ ...p, ai: { ...p.ai, model } }));
                    }}
                  />
                </label>
              </>
            )}
          </div>
          {seen.siteless && (
            <p>
              No company website was found in “{seen.site}”. Choose another
              field, or company data stays empty.
            </p>
          )}
          {!seen.site && (
            <p>
              No field with websites is chosen, so only fields in your file can
              be used. Company data and the web need a website.
            </p>
          )}
          {seen.missed && (
            <p className="notice" role="status">
              <span>
                <strong>Did you mean companies in the United States?</strong> No
                line asks about that yet.
              </span>
              <button
                type="button"
                onClick={() =>
                  add("ask", {
                    question: "Is this company based in the United States?",
                  })
                }
              >
                Add a question for it
              </button>
            </p>
          )}
          {plan.left.map((role) => (
            <p key={role}>
              Finding people is not on this screen yet, so “{role}” is left out.
              After you save the plan, “Add column” has “A person at each
              company”.
            </p>
          ))}
          <ol className={styles.lines}>
            {lines.map((line, i) => (
              <Line
                key={line.id}
                line={line}
                number={i + 1}
                fields={table.fields}
                change={(now) => edit(line.id, now)}
                split={() => {
                  next.current = `li:nth-child(${i + 1}) textarea`;
                  change((p) => replaceLine(p, line.id));
                }}
                remove={() => {
                  next.current = "[data-add] button";
                  change((p) => removeLine(p, line.id));
                }}
              />
            ))}
          </ol>
          <div className={styles.add} data-add>
            <span>Add a line:</span>
            <button type="button" onClick={() => add("ask")}>
              Yes or no question
            </button>
            {Object.entries(FACTS)
              .filter(([kind]) => !lines.some((l) => l.kind === kind))
              .map(([kind, fact]) => (
                <button key={kind} type="button" onClick={() => add(kind)}>
                  {fact.title}
                </button>
              ))}
          </div>
          <div className={styles.sum}>
            {lines.length > 0 && (
              <>
                <h3>
                  {deciding
                    ? `Fits when: ${seen.words}`
                    : "Nothing decides who fits"}
                </h3>
                {deciding ? (
                  <p>
                    Saved as the column {seen.fit}: <code>{seen.formula}</code>
                  </p>
                ) : (
                  <p>
                    Every line is only shown, so no column says which companies
                    fit.
                  </p>
                )}
                {known.setup.test_mode ? (
                  <p>In test mode everything is free.</p>
                ) : (
                  <p>{costs(seen)}</p>
                )}
              </>
            )}
            {seen.warnings.map((warning) => (
              <p key={warning}>{warning}</p>
            ))}
            {plan.extra.length > 0 && (
              <button
                type="button"
                onClick={() => change((p) => ({ ...p, extra: [] }))}
              >
                Remove {plan.extra.map((part) => `“${part}”`).join(", ")} from
                the rule
              </button>
            )}
            <div role="status">
              {seen.problems.length > 0 && (
                <>
                  <p>Before you can use this plan:</p>
                  <ul className={styles.problems}>
                    {seen.problems.map((problem) => (
                      <li key={problem}>{problem}</li>
                    ))}
                  </ul>
                </>
              )}
            </div>
            <div className={styles.add}>
              <button className="primary" disabled={seen.problems.length > 0}>
                Use this plan
              </button>
              {seen.toKeys && (
                <button type="button" onClick={openKeys}>
                  Go to Keys
                </button>
              )}
            </div>
          </div>
        </form>
      )}
    </section>
  );
}

/**
 * Says on the Grid that a plan was saved, and which key it still lacks. While
 * another plan is being made, `quiet` leaves only the warning.
 */
export function PlanSaved({
  tableId,
  names,
  manage,
  earlier,
  quiet,
  openKeys,
  close,
}) {
  // Null until the check is done, so closing cannot get ahead of a warning.
  const [lacking, setLacking] = useState(null);
  const box = useRef(null);
  useEffect(() => {
    if (document.activeElement === document.body) box.current?.focus();
    let old = false;
    // Only a warning, so the page works without it.
    Promise.all([
      api("/keys"),
      api(`/v1/tables/${tableId}/columns?limit=500`),
      api("/v1/settings"),
    ])
      .then(([keys, columns, { test_mode }]) => {
        if (!old)
          setLacking(test_mode ? [] : missingCheckers(columns, names, keys));
      })
      .catch(() => !old && setLacking([]));
    return () => {
      old = true;
    };
  }, [names]);
  const services = (lacking || []).map(providerName).join(" and ");
  return (
    <>
      {!quiet && (
        <div className="notice" role="status" ref={box} tabIndex={-1}>
          <span>
            Your plan is saved as {names.length} new{" "}
            {names.length === 1 ? "column" : "columns"}. Nothing has run yet.
            “Start run” shows the price first.
            {earlier &&
              " That was the first time you chose “Use this plan”. If you changed the plan after that, the change is not in it."}
          </span>
          {/* Closing this must not hide the warning below. */}
          {lacking?.length === 0 && (
            <button type="button" onClick={close}>
              Close
            </button>
          )}
        </div>
      )}
      {lacking?.length > 0 && (
        <p role="alert">
          <span>
            Do not start a run yet. This server checks proof with {services},
            and there is no key for it. Answers from the web would be paid for
            and then fail.{" "}
            {manage
              ? `Save a key for ${services} first.`
              : `Ask a workspace owner to save a key for ${services} first.`}
          </span>
          {manage && (
            <button type="button" className={styles.keep} onClick={openKeys}>
              Go to Keys
            </button>
          )}
        </p>
      )}
    </>
  );
}
