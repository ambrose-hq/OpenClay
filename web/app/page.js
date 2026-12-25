"use client";
import { useEffect, useMemo, useState } from "react";
import Account from "./account";
import AddColumn from "./components/AddColumn";
import Ask from "./components/Ask";
import ColumnForm from "./components/ColumnForm";
import Columns from "./components/Columns";
import Email from "./components/Email";
import Export from "./components/Export";
import GetStarted from "./components/GetStarted";
import Grid from "./components/Grid";
import History from "./components/History";
import ImportResult from "./components/ImportResult";
import Keys from "./components/Keys";
import Logo from "./components/Logo";
import Note from "./components/Note";
import Reports from "./components/Reports";
import Rows from "./components/Rows";
import Scenario from "./components/Scenario";
import Schedule from "./components/Schedule";
import StartList from "./components/StartList";
import api from "./lib/api";
import { explain } from "./lib/errors";
import { controlRun, runText } from "./lib/runs";
import { thresholdName, withThreshold } from "./lib/simulate";
import { LINKS, askForStar, remember, remembered } from "./lib/start";

const TABS = [
  "Grid",
  "Ask",
  "Add column",
  "Simulate",
  "Email",
  "Schedule",
  "Reports",
  "Export",
];
const store = () => window.localStorage;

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
    [menu, setMenu] = useState(false);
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
      setError(explain(e.message, table, sent));
    } finally {
      setBusy(false);
    }
  }
  async function open(next, imported = null) {
    const list = await api("/tables");
    const selected = next || list[0]?.id;
    const data = selected ? await loadTable(selected) : null;
    setTables(list);
    setId(selected || "");
    setTable(data);
    setPage(
      selected
        ? "Grid"
        : remembered(store).hidden
          ? "Start a list"
          : "Get started",
    );
    setReport(imported);
    setResults([]);
    setBudget(String(Number(data?.run?.budget ?? 0)));
    setEach(String(Number(data?.run?.cell_budget ?? 0)));
  }
  async function update() {
    setTable(await loadTable(id));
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
  async function refreshKeys() {
    setKeys(await api("/keys"));
  }
  const limits = { budget, cell_budget: each };
  const running = run?.status === "running";
  const outdated = table?.rows.filter((row) => row.outdated.length) || [];
  // Keeps its identity while nothing changed, because the Grid reads every row anew.
  const shown = useMemo(
    () =>
      table && { ...table, columns: table.columns.filter((c) => !c.hidden) },
    [table],
  );
  const rules = table?.columns.some((c) => c.kind === "reasoning");
  const hidden = table ? table.columns.length - shown.columns.length : 0;
  const outdatedCount = outdated.reduce((n, row) => n + row.outdated.length, 0);
  function control(action) {
    act(async () => {
      await controlRun(action, base, run?.id, limits);
      await update();
    });
  }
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
  const showing = ["Columns", "Rows"].includes(page) ? "Grid" : page;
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
              onChange={(e) => act(() => open(+e.target.value))}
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
        {table && ["Grid", "Add column", "Simulate"].includes(page) && (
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
                  className="primary"
                  disabled={running}
                  onClick={() => control("start")}
                >
                  Start run
                </button>
                <button disabled={!running} onClick={() => control("stop")}>
                  Stop
                </button>
                {["paused", "stopped"].includes(run?.status) && (
                  <button onClick={() => control("resume")}>Resume</button>
                )}
                {run && <span role="status">{runText(run)}</span>}
              </>
            )}
          </div>
        )}
        {/* Hidden, not removed, so coming back to the Grid does not move focus. */}
        {report && (
          <div hidden={page !== "Grid"}>
            <ImportResult report={report} close={() => setReport(null)} />
          </div>
        )}
        {page === "Grid" && table && (
          <>
            <div className="title">
              <h2>
                {table.name} · {table.rows.length} rows
              </h2>
              <button onClick={() => visit("Columns")}>
                Columns{hidden > 0 && ` (${hidden} hidden)`}
              </button>
              <button onClick={() => visit("Rows")}>Rows</button>
            </div>
            {outdatedCount > 0 && run?.status !== "running" && (
              <p className="notice" role="status">
                {outdatedCount.toLocaleString()}{" "}
                {outdatedCount === 1 ? "answer is" : "answers are"} out of date
                because a fact behind {outdatedCount === 1 ? "it" : "them"}{" "}
                changed.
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
            <Grid
              key={id}
              table={shown}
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
          </>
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
        {table && page === "Columns" && (
          <Columns
            key={id}
            act={act}
            table={table}
            tableId={id}
            changed={update}
            back={() => visit("Grid")}
          />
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
          />
        )}
        {table && page === "Reports" && (
          <Reports key={id} table={table} tableId={id} act={act} />
        )}
        {table && page === "Export" && (
          <Export key={id} table={table} tableId={id} act={act} />
        )}
        {page === "Get started" && started && (
          <GetStarted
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
            act={act}
            table={table}
            tableId={id}
            imported={(result) => open(result.table_id, result)}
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
          close={() => setCell(null)}
        />
      )}
    </main>
  );
}
