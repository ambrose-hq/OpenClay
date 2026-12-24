"use client";
import { useEffect, useState } from "react";
import Account from "./account";
import AddColumn from "./components/AddColumn";
import Ask from "./components/Ask";
import ColumnForm from "./components/ColumnForm";
import Email from "./components/Email";
import Grid from "./components/Grid";
import History from "./components/History";
import ImportResult from "./components/ImportResult";
import Keys from "./components/Keys";
import Note from "./components/Note";
import Reports from "./components/Reports";
import Scenario from "./components/Scenario";
import Schedule from "./components/Schedule";
import StartList from "./components/StartList";
import api from "./lib/api";
import { explain } from "./lib/errors";
import { money } from "./lib/format";
import { controlRun } from "./lib/runs";
import { thresholdName, withThreshold } from "./lib/simulate";

const MORE = ["Email", "Schedule", "Reports"];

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
    setPage(selected ? "Grid" : "Start a list");
    setReport(imported);
    setResults([]);
    setBudget(String(Number(data?.run?.budget ?? 0)));
    setEach(String(Number(data?.run?.cell_budget ?? 0)));
  }
  async function update() {
    setTable(await loadTable(id));
  }
  useEffect(() => {
    act(() => open());
  }, []);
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
  const outdatedCount = outdated.reduce((n, row) => n + row.outdated.length, 0);
  function control(action) {
    act(async () => {
      await controlRun(action, base, run?.id, limits);
      await update();
    });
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
  return (
    <main>
      <header className="top">
        <h1>Open Prospect</h1>
        {!!tables.length && (
          <select
            aria-label="Table"
            value={id}
            onChange={(e) => act(() => open(+e.target.value))}
          >
            {tables.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name} · {t.id}
              </option>
            ))}
          </select>
        )}
        <nav>
          {[
            ...(id ? ["Grid", "Ask", "Add column", "Simulate", ...MORE] : []),
            "Start a list",
            "Keys",
          ].map((p) => (
            <button
              key={p}
              aria-pressed={p === page}
              disabled={busy}
              onClick={() => {
                setPage(p);
                setError("");
                if (p === "Keys") act(refreshKeys);
              }}
            >
              {p}
            </button>
          ))}
        </nav>
        {id && (
          <a className="export" href={"/api" + base + "/export"}>
            Export CSV
          </a>
        )}
        <Account />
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
                {run && (
                  <span role="status">
                    {run.status} {run.reason} ·{" "}
                    {run.done + run.skipped + run.failed + run.unsupported}/
                    {run.total} · {run.failed} failed · {run.unsupported}{" "}
                    unsupported · {money(run.spent)} spent ·{" "}
                    {money(run.reserved || 0)} reserved
                  </span>
                )}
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
            <h2>
              {table.name} · {table.rows.length} rows
            </h2>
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
            <Grid
              key={id}
              table={table}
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
            key={id}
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
        {table && page === "Simulate" && (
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
