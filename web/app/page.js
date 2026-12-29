"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import Account from "./account";
import AddColumn from "./components/AddColumn";
import Ask from "./components/Ask";
import Automate from "./components/Automate";
import ColumnForm from "./components/ColumnForm";
import Columns from "./components/Columns";
import Copies from "./components/Copies";
import Email from "./components/Email";
import Export from "./components/Export";
import Filters, { Nothing } from "./components/Filters";
import GetStarted from "./components/GetStarted";
import Grid from "./components/Grid";
import History from "./components/History";
import ImportResult from "./components/ImportResult";
import Keys from "./components/Keys";
import Logo from "./components/Logo";
import Note from "./components/Note";
import Plan, { PlanSaved } from "./components/Plan";
import Reports from "./components/Reports";
import Rows from "./components/Rows";
import RunChoices from "./components/RunChoices";
import { SampleNotice } from "./components/Sample";
import Scenario from "./components/Scenario";
import Schedule from "./components/Schedule";
import StartList from "./components/StartList";
import Templates from "./components/Templates";
import { openSample } from "./lib/sample";
import api from "./lib/api";
import { explain } from "./lib/errors";
import {
  NONE,
  address,
  arrange,
  isActive,
  nextSort,
  pick,
  plainly,
  same,
} from "./lib/filters";
import { newPlan } from "./lib/plan";
import { controlRun, runText, updateCost } from "./lib/runs";
import { thresholdName, withThreshold } from "./lib/simulate";
import { LINKS, askForStar, lastList, remember, remembered } from "./lib/start";
import { ignoreSecondTap } from "./lib/taps";

const TABS = [
  "Grid",
  "Ask",
  "Add column",
  "Templates",
  "Simulate",
  "Email",
  "New rows",
  "Schedule",
  "Reports",
  "Export",
];
const STALE = ["Table already running", "Choose existing columns"];
const store = () => window.localStorage;
const lists = lastList(() => window.sessionStorage);

async function loadTable(id) {
  const [table, answers] = await Promise.all([
    api("/tables/" + id),
    api("/v1/tables/" + id + "/accuracy"),
  ]);
  const corrected = Object.fromEntries(
    answers.map((a) => [a.column_id, a.corrected]),
  );
  return { ...table, corrected };
}

// Forms can be long, so bring a new error at the top of the page into view.
function reveal(alert) {
  alert?.scrollIntoView({ block: "nearest" });
}

export default function Home() {
  const [tables, setTables] = useState([]),
    [table, setTable] = useState(null),
    [id, setId] = useState("");
  const [page, setPage] = useState("Grid"),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const [keys, setKeys] = useState([]),
    [cell, setCell] = useState(null),
    [noteRow, setNoteRow] = useState(null),
    [results, setResults] = useState([]),
    [report, setReport] = useState(null);
  // Unknown until the browser's storage is read, so nothing flashes up first.
  const [started, setStarted] = useState(null),
    [menu, setMenu] = useState(false),
    // The table and page that the open panel was opened for.
    [choosing, setChoosing] = useState("");
  // The goal typed before there is a table, then each table's plan that is not
  // saved yet, and the columns of a plan that was just saved.
  const [goal, setGoal] = useState(""),
    [plans, setPlans] = useState({}),
    [planned, setPlanned] = useState({});
  // What the Grid is asked to show, the saved view it came from, and the row
  // ids that the server found for it.
  const [query, setQuery] = useState(NONE),
    [view, setView] = useState(null),
    // By table, because a slow list can arrive after another table is opened.
    [views, setViews] = useState({}),
    [found, setFound] = useState(null),
    [said, setSaid] = useState("");
  const title = useRef(null),
    starter = useRef(null),
    going = useRef(null),
    current = useRef(id),
    asks = useRef(0);
  const [budget, setBudget] = useState("0"),
    [each, setEach] = useState("0");
  const base = "/tables/" + id,
    run = table?.run;
  // `sent` is the column or criterion a form sent, so a refusal can name it.
  async function act(fn, sent) {
    setError("");
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      // Someone else started a run or deleted a column, so load the table again.
      if (STALE.includes(e.message)) await update().catch(() => {});
      setError(explain(e.message, table, sent));
    } finally {
      setBusy(false);
    }
  }
  async function open(next, imported = null, place = "Grid") {
    const list = await api("/tables");
    const selected = next || lists.read(list) || list[0]?.id;
    const data = selected ? await loadTable(selected) : null;
    setTables(list);
    if (selected !== id) openView(null);
    setId(selected || "");
    if (selected) lists.keep(selected);
    setTable(data);
    setPage(
      selected
        ? place
        : remembered(store).hidden
          ? "Start a list"
          : "Get started",
    );
    setReport(imported);
    setResults([]);
    setBudget(String(Number(data?.run?.budget ?? 0)));
    setEach(String(Number(data?.run?.cell_budget ?? 0)));
  }
  const sample = () => act(() => openSample(open));
  const showRunTools =
    table &&
    !table.sample_researched_on &&
    ["Grid", "Add column", "Simulate"].includes(page);
  current.current = id;
  async function update() {
    const data = await loadTable(id);
    // Another table can be open by the time a slow answer arrives.
    if (current.current === id) setTable(data);
    return data;
  }
  /** Say what happened to a view. An older error no longer matters then. */
  function say(words) {
    setSaid(words);
    setError("");
  }
  function openView(next, asked = next?.query || NONE) {
    setView(next);
    setQuery(asked);
    setSaid("");
  }
  async function loadViews() {
    const ask = ++asks.current;
    const list = await api("/v1/tables/" + id + "/views?limit=500");
    // An older list that arrives late must not replace a newer one.
    setViews((all) =>
      all[id]?.ask > ask ? all : { ...all, [id]: { ask, list } },
    );
    return list;
  }
  useEffect(() => {
    setStarted(remembered(store));
    act(() => open());
  }, []);
  const note = (change) => setStarted(remember(store, change));
  useEffect(() => {
    if (run?.status !== "running") return;
    let cancelled = false;
    let timer;
    async function poll() {
      try {
        const status = await api("/runs/" + run.id);
        if (cancelled) return;
        if (status.status !== "running") {
          const data = await loadTable(id);
          if (!cancelled) setTable(data);
          return;
        }
        setTable((t) => ({ ...t, run: status }));
      } catch (e) {
        if (!cancelled) setError(e.message);
      }
      if (!cancelled) timer = setTimeout(poll, 1200);
    }
    timer = setTimeout(poll, 600);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [id, run?.id, run?.status, busy]);
  const rows = table?.rows;
  // Reads the matching ids again whenever the rows were loaded again.
  useEffect(() => {
    if (!rows || !isActive(query)) return setFound(null);
    let cancelled = false;
    async function read() {
      const saved = view && same(view.query, query);
      const [match, list] = await Promise.all([
        api(address(id, query, view)),
        // Only to notice changes, so the rows still show without it.
        saved && loadViews().catch(() => null),
      ]);
      if (cancelled) return;
      const ids = match.rows.map((row) => row.id);
      setFound({ query, ids });
      // Rows that someone else added since the table was loaded.
      if (pick(rows, ids).length < ids.length) {
        const data = await loadTable(id).catch(() => null);
        if (data && !cancelled) return setTable(data);
      }
      if (!list || cancelled) return;
      // Someone else can change a saved view. Then show what it asks for now.
      const now = list.find((v) => v.id === view.id);
      if (now && !same(now.query, query)) {
        openView(now);
        setSaid(`Someone changed “${now.name}”. This is what it shows now.`);
      } else if (now && now.name !== view.name) setView({ ...now, query });
    }
    read().catch((e) => {
      if (cancelled) return;
      if (e.message !== "Unknown view")
        return setFound({ query, problem: plainly(e.message) });
      openView(null);
      loadViews().catch(() => {});
      setSaid(`Someone deleted “${view.name}”. These are all the rows.`);
    });
    return () => {
      cancelled = true;
    };
  }, [id, rows, query, view]);
  async function refreshKeys() {
    setKeys(await api("/keys"));
  }
  const limits = { budget, cell_budget: each };
  const running = run?.status === "running";
  // A choice must never reach another table, page or run.
  const place = page + " " + id;
  const choose = showRunTools && choosing === place && !running;
  useEffect(() => setChoosing(""), [place, running]);
  const outdated = table?.rows.filter((row) => row.outdated.length) || [];
  // Keeps its identity while nothing changed, because the Grid reads every row anew.
  const shown = useMemo(
    () =>
      table && { ...table, columns: table.columns.filter((c) => !c.hidden) },
    [table],
  );
  const rules = table?.columns.some((c) => c.kind === "reasoning");
  const listed = useMemo(
    () => rows && arrange(rows, query, found),
    [rows, query, found],
  );
  const waiting = isActive(query) && found?.query !== query;
  const problem = !waiting && found?.problem;
  // Undefined without a filter, and while the server has not answered.
  const matching =
    !waiting && listed?.narrowed ? listed.rows.length : undefined;
  const hidden = table ? table.columns.length - shown.columns.length : 0;
  const outdatedCount = outdated.reduce((n, row) => n + row.outdated.length, 0);
  function control(action) {
    act(async () => {
      await controlRun(action, base, run?.id, limits);
      await update();
    });
  }
  /** Start the run that was priced. */
  const begin = (selection) =>
    act(async () => {
      await controlRun("start", base, undefined, limits, selection);
      setPlanned(drop);
      setChoosing("");
      await update();
    });
  function visit(next) {
    setPage(next);
    setError("");
    if (next === "Keys") act(refreshKeys);
  }
  function save(kind, data) {
    act(async () => {
      if (page === "Simulate") {
        const { scenario, target_count, ...criterion } = data;
        setResults([
          await api(base + "/simulate", {
            name: scenario,
            criterion,
            budget,
            ...(target_count && { target_count: Number(target_count) }),
          }),
        ]);
      } else {
        await api(base + "/" + kind, data);
        setPage("Grid");
      }
      await update();
    }, data);
  }
  const plan = plans[id];
  const changePlan = (change) =>
    setPlans((all) => (all[id] ? { ...all, [id]: change(all[id]) } : all));
  const drop = (all) => ({ ...all, [id]: undefined });
  function openPlan() {
    if (!plan) setPlans({ ...plans, [id]: newPlan("") });
    visit("Plan");
  }
  function leavePlan() {
    visit("Grid");
    // The button that had the focus is gone.
    setTimeout(() => title.current?.focus());
  }
  const planning = !!(plan?.lines || plan?.goal);
  /** Open the table that was just filled, and its plan when there is a goal. */
  async function imported(result) {
    const wanted = goal.trim();
    const to = result.table_id;
    if (!wanted) return open(to, result);
    // Edits to an older plan of this table stay, next to the new goal.
    setPlans((all) => ({
      ...all,
      [to]: all[to]?.lines ? { ...all[to], goal: wanted } : newPlan(wanted),
    }));
    await open(to, result, "Plan");
    setGoal("");
  }
  const showing = ["Columns", "Workflow", "Rows", "Copies", "Plan"].includes(
    page,
  )
    ? "Grid"
    : page;
  const link = (name) =>
    name && (
      <button
        key={name}
        aria-pressed={name === showing}
        disabled={busy}
        onClick={(e) => {
          // On a phone the tabs scroll sideways, so bring this one into view.
          e.currentTarget.scrollIntoView({
            block: "nearest",
            inline: "center",
          });
          visit(name);
        }}
      >
        {name}
      </button>
    );
  return (
    <main>
      <header className="top">
        <div className="bar">
          <h1 className="brand">
            <Logo />
            Open Prospect
          </h1>
          {!!tables.length && (
            <select
              aria-label="Table"
              value={id}
              // Off while the page works, so nobody leaves a table mid-save.
              disabled={busy}
              onChange={async (e) => {
                const menu = e.currentTarget;
                await act(() => open(+e.target.value));
                // Being off took the focus away.
                setTimeout(() => {
                  if (document.activeElement === document.body) menu.focus();
                });
              }}
            >
              {tables.map((t) => (
                <option key={t.id} value={t.id}>
                  {tables.filter((o) => o.name === t.name).length > 1
                    ? `${t.name} (${t.id})`
                    : t.name}
                </option>
              ))}
            </select>
          )}
          <nav className="menu" aria-label="Workspace">
            {link(started && !started.hidden && "Get started")}
            {link("Start a list")}
            {link("Keys")}
          </nav>
          <Account open={menu} setOpen={setMenu} />
          <a
            className="github"
            href={LINKS.github}
            target="_blank"
            rel="noopener"
            aria-label="Open Prospect on GitHub"
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path d="M8 0a8 8 0 0 0-2.53 15.59c.4.07.55-.17.55-.38v-1.49c-2.23.48-2.7-.94-2.7-.94-.36-.92-.89-1.17-.89-1.17-.73-.5.05-.49.05-.49.8.06 1.23.83 1.23.83.71 1.22 1.87.87 2.33.66.07-.52.28-.87.5-1.07-1.77-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.01.08-2.12 0 0 .67-.21 2.2.82a7.7 7.7 0 0 1 4 0c1.53-1.03 2.2-.82 2.2-.82.44 1.11.16 1.92.08 2.12.51.56.82 1.28.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48v2.19c0 .21.15.46.55.38A8 8 0 0 0 8 0Z" />
            </svg>
          </a>
        </div>
        {!!id && (
          <nav className="tabs" aria-label="This table">
            {TABS.map(link)}
          </nav>
        )}
      </header>
      {error && (
        <p role="alert" ref={reveal}>
          {error}
        </p>
      )}
      {busy && (
        <p className="working" role="status">
          Working…
        </p>
      )}
      <fieldset disabled={busy}>
        {table?.sample_researched_on && ["Grid", "Simulate"].includes(page) && (
          <SampleNotice
            day={table.sample_researched_on}
            addKeys={() => visit("Keys")}
          />
        )}
        {showRunTools && (
          <div className="tools">
            <label>
              Budget ($)
              <input
                type="number"
                min="0"
                step="any"
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
              />
            </label>
            {page !== "Simulate" && (
              <>
                <label>
                  Per cell ($)
                  <input
                    type="number"
                    min="0"
                    step="any"
                    value={each}
                    onChange={(e) => setEach(e.target.value)}
                  />
                </label>
                {/* Each keeps its place, so a second click on Stop cannot start a run. */}
                <button
                  ref={starter}
                  className={choose ? undefined : "primary"}
                  aria-expanded={choose}
                  disabled={running || !table.columns.length}
                  onClick={(e) => {
                    // A double click must not close it again, or press Resume.
                    ignoreSecondTap(e);
                    // An older refusal says nothing about the next run.
                    if (!choose) setError("");
                    setChoosing(choose ? "" : place);
                  }}
                >
                  Start run
                </button>
                <button disabled={!running} onClick={() => control("stop")}>
                  Stop
                </button>
                {["paused", "stopped"].includes(run?.status) && (
                  <button onClick={() => control("resume")}>Resume</button>
                )}
                {!table.columns.length && (
                  <span>Add a column first, then you can start a run.</span>
                )}
                {run && (
                  <span role="status" ref={going} tabIndex={-1}>
                    {runText(run)}
                  </span>
                )}
              </>
            )}
          </div>
        )}
        {choose && (
          <RunChoices
            base={base}
            table={table}
            onGrid={page === "Grid"}
            query={query}
            matching={matching}
            problem={problem}
            limits={limits}
            reload={update}
            start={begin}
            // "Start run" is off now, and on Stop a second Enter would stop it.
            started={() =>
              current.current === id &&
              (going.current || starter.current)?.focus()
            }
            cancel={() => {
              setChoosing("");
              starter.current.focus();
            }}
          />
        )}
        {/* Hidden, not removed, so coming back to the Grid does not move focus. */}
        {report && (
          <div hidden={!["Grid", "Plan"].includes(page)}>
            <ImportResult report={report} close={() => setReport(null)} />
          </div>
        )}
        {page === "Grid" && table && (
          <>
            {planned[id] && (
              <PlanSaved
                key={"planned " + id}
                tableId={id}
                {...planned[id]}
                quiet={planning}
                openKeys={() => visit("Keys")}
                close={() => {
                  setPlanned(drop);
                  title.current.focus();
                }}
              />
            )}
            <div className="title">
              <h2 ref={title} tabIndex={-1}>
                {table.name} ·{" "}
                <span role="status">
                  {listed.narrowed && `${listed.rows.length} of `}
                  {table.rows.length} {table.rows.length === 1 ? "row" : "rows"}
                </span>
              </h2>
              {planning ? (
                <button className="primary" onClick={openPlan}>
                  Back to the plan
                </button>
              ) : (
                !table.columns.length && (
                  <button className="primary" onClick={openPlan}>
                    Plan the research
                  </button>
                )
              )}
              <button onClick={() => visit("Columns")}>
                Columns{hidden > 0 && ` (${hidden} hidden)`}
              </button>
              <button onClick={() => visit("Workflow")}>Workflow</button>
              <button onClick={() => visit("Rows")}>Rows</button>
              <button onClick={() => visit("Copies")}>Copies</button>
            </div>
            <Filters
              key={"filters " + id}
              act={act}
              table={table}
              rows={listed.rows}
              tableId={id}
              query={query}
              change={setQuery}
              view={view}
              open={openView}
              views={views[id]?.list || []}
              loadViews={loadViews}
              running={running}
              said={said}
              say={say}
            />
            {outdatedCount > 0 && run?.status !== "running" && (
              <p className="notice" role="status">
                {outdatedCount.toLocaleString()}{" "}
                {outdatedCount === 1 ? "answer is" : "answers are"} out of date
                because {outdatedCount === 1 ? "its" : "their"} question, or a
                fact behind {outdatedCount === 1 ? "it" : "them"}, changed.{" "}
                {updateCost(limits)}
                <button
                  onClick={() =>
                    act(async () => {
                      await api(base + "/runs", {
                        ...limits,
                        row_ids: outdated.map((row) => row.id),
                        column_ids: [
                          ...new Set(outdated.flatMap((row) => row.outdated)),
                        ],
                      });
                      await update();
                    })
                  }
                >
                  Update {outdatedCount === 1 ? "it" : "them"}
                </button>
              </p>
            )}
            {started && askForStar(run, started) && (
              <p className="notice">
                <span>
                  Found this useful?{" "}
                  <a
                    href={LINKS.github}
                    target="_blank"
                    rel="noopener"
                    onClick={() => note({ github: true })}
                  >
                    Star us on GitHub
                  </a>{" "}
                  so other people can find it.
                </span>
                <button onClick={() => note({ asked: true })}>No thanks</button>
              </p>
            )}
            {problem || (listed.narrowed && !listed.rows.length) ? (
              <Nothing
                problem={problem}
                retry={() => {
                  setQuery({ ...query });
                  title.current.focus();
                }}
                clear={() => {
                  setQuery(problem ? NONE : { ...query, filters: [] });
                  title.current.focus();
                }}
              />
            ) : (
              <Grid
                key={id}
                table={shown}
                rows={listed.rows}
                query={(isActive(query) && found?.query) || NONE}
                waiting={waiting}
                sortBy={(target) => {
                  setSaid("");
                  setQuery({
                    ...query,
                    sort: nextSort(query.sort, target, table.rows),
                  });
                }}
                inspect={(row, column) => setCell({ row, column })}
                note={setNoteRow}
                tag={(row) => {
                  const tags = prompt(
                    "Comma-separated segment tags",
                    row.tags.join(", "),
                  );
                  if (tags !== null)
                    act(async () => {
                      await api(
                        base + "/rows/" + row.id,
                        {
                          tags: tags
                            .split(",")
                            .map((v) => v.trim())
                            .filter(Boolean),
                        },
                        "PATCH",
                      );
                      await update();
                    });
                }}
              />
            )}
          </>
        )}
        {table && page === "Plan" && plan && (
          <Plan
            key={"Plan " + id}
            act={act}
            table={table}
            tableId={id}
            plan={plan}
            change={changePlan}
            reload={update}
            saved={async (names, manage, earlier) => {
              setPlans(drop);
              setPlanned((all) => ({
                ...all,
                [id]: { names, manage, earlier },
              }));
              if (current.current === id) setPage("Grid");
              await update();
            }}
            openKeys={() => visit("Keys")}
            back={leavePlan}
            discard={() => {
              setPlans(drop);
              leavePlan();
            }}
          />
        )}
        {/* Hidden, not removed, so the answers stay while you look at the Grid. */}
        {table && (
          <Ask
            key={"Ask " + id}
            hidden={page !== "Ask"}
            act={act}
            table={table}
            tableId={id}
            inspect={(row, column) => setCell({ row, column })}
            added={async () => {
              setPage("Grid");
              await update();
            }}
          />
        )}
        {table && ["Columns", "Workflow"].includes(page) && (
          <Columns
            key={page + id}
            asWorkflow={page === "Workflow"}
            act={act}
            table={table}
            tableId={id}
            changed={update}
            openTable={open}
            back={() => visit("Grid")}
          />
        )}
        {table && page === "Copies" && (
          <Copies
            key={id}
            act={act}
            table={table}
            tableId={id}
            open={open}
            back={() => visit("Grid")}
          />
        )}
        {table && page === "New rows" && (
          <Automate key={id} act={act} table={table} tableId={id} />
        )}
        {table && page === "Rows" && (
          <Rows
            key={id}
            act={act}
            table={table}
            tableId={id}
            changed={update}
            back={() => visit("Grid")}
          />
        )}
        {table && page === "Email" && (
          <Email key={id} table={table} tableId={id} act={act} />
        )}
        {table && page === "Schedule" && (
          <Schedule
            key={id}
            table={table}
            tableId={id}
            act={act}
            inspect={(row, column) => setCell({ row, column })}
            added={update}
          />
        )}
        {table && page === "Reports" && (
          <Reports key={id} table={table} tableId={id} act={act} />
        )}
        {table && page === "Export" && (
          <Export
            key={id}
            table={table}
            tableId={id}
            act={act}
            query={query}
            view={view}
            matching={matching}
            problem={problem}
            retry={() => setQuery({ ...query })}
            running={running}
            account={{ menu, open: () => setMenu(true) }}
          />
        )}
        {page === "Get started" && started && (
          <GetStarted
            sample={sample}
            act={act}
            tables={tables.length}
            opened={started}
            open={(link) => note({ [link]: true })}
            go={(step) =>
              step === "invite"
                ? setMenu("invite")
                : visit(step === "key" ? "Keys" : "Start a list")
            }
            hide={() => {
              note({ hidden: true });
              visit(id ? "Grid" : "Start a list");
            }}
          />
        )}
        {page === "Keys" && (
          <Keys act={act} keys={keys} refresh={refreshKeys} />
        )}
        {page === "Start a list" && (
          <StartList
            sample={sample}
            act={act}
            table={table}
            tableId={id}
            imported={imported}
            goal={goal}
            setGoal={setGoal}
            clearError={() => setError("")}
            account={{ menu, open: () => setMenu(true) }}
          />
        )}
        {table && page === "Add column" && (
          <AddColumn
            key={id}
            act={act}
            table={table}
            tableId={id}
            save={save}
            added={async () => {
              setPage("Grid");
              await update();
            }}
          />
        )}
        {table && page === "Templates" && (
          <Templates
            key={"Templates " + id}
            act={act}
            table={table}
            tableId={id}
            added={async () => {
              setPage("Grid");
              await update();
            }}
          />
        )}
        {table && page === "Simulate" && !rules && (
          <div className="empty">
            <h2>Simulate a change</h2>
            <p>
              Simulate shows which companies join or drop out when you change a
              yes or no rule. This table has no rule yet, so add one first.
            </p>
            <button className="primary" onClick={() => visit("Add column")}>
              Add a column
            </button>
          </div>
        )}
        {table && page === "Simulate" && rules && (
          <ColumnForm
            table={table}
            save={save}
            simulate
            propose={(column, text, accept) =>
              act(
                async () =>
                  accept(
                    (await api(base + "/propose", { column, text })).formula,
                  ),
                // The phrase ends with the name of the column to use.
                { name: column, depends_on: [text.trim().split(" ").pop()] },
              )
            }
          />
        )}
        {page === "Simulate" && table && (
          <>
            {!!table.scenarios.length && (
              <form
                className="pick"
                onSubmit={(e) => {
                  e.preventDefault();
                  const ids = new FormData(e.currentTarget).getAll("ids");
                  if (ids.length)
                    act(async () =>
                      setResults(
                        ids.length === 1
                          ? [await api("/scenarios/" + ids[0])]
                          : await api(
                              "/scenarios/compare?ids=" + ids.join("&ids="),
                            ),
                      ),
                    );
                }}
              >
                {table.scenarios.map((s) => (
                  <label key={s.id}>
                    <input type="checkbox" name="ids" value={s.id} />
                    {s.name} · {s.status}
                  </label>
                ))}
                <button>View or compare</button>
              </form>
            )}
            {rules && !results.length && !table.scenarios.length && (
              <div className="empty">
                <h3>Try a different rule before you use it</h3>
                <p>
                  Write a rule, such as “at least 500 employees”, and choose
                  Preview. You see which companies would join, drop out or stay.
                  It reuses the facts you already have, and the table changes
                  only when you apply it.
                </p>
              </div>
            )}
            <div className="compare">
              {results.map((r) => (
                <Scenario
                  key={r.id}
                  result={r}
                  tryOption={(option) =>
                    act(async () => {
                      const next = await api(base + "/simulate", {
                        name: `${thresholdName(option)} ${option.value}`,
                        criterion: withThreshold(r, option),
                        budget,
                        target_count: r.summary.target_count,
                      });
                      setResults([r, next]);
                      await update();
                    })
                  }
                  change={(action, segment) =>
                    act(async () => {
                      const path = "/scenarios/" + r.id;
                      await api(
                        path + "/" + action,
                        action === "refresh" ? { budget } : { segment },
                      );
                      setResults([await api(path)]);
                      await update();
                    })
                  }
                />
              ))}
            </div>
          </>
        )}
      </fieldset>
      {noteRow && (
        <Note row={noteRow} changed={update} close={() => setNoteRow(null)} />
      )}
      {cell && (
        <History
          base={base}
          row={cell.row}
          column={cell.column}
          title={cell.row.inputs[table.fields[0]] || "Row " + cell.row.id}
          changed={update}
          close={() => {
            setCell(null);
            // A correction can take the row out of the list, and focus with it.
            setTimeout(() => {
              if (
                query.filters.length &&
                document.activeElement === document.body
              )
                title.current?.focus();
            });
          }}
        />
      )}
    </main>
  );
}
