"use client";
import { useEffect, useRef, useState } from "react";
import { Brand, ThemeSwitch, Icon } from "./shell";

async function api(path, body, method = body ? "POST" : "GET") {
  const res = await fetch("/api" + path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  if (res.status === 204) return;
  const data = await res.json().catch(() => null);
  if (!res.ok)
    throw new Error(
      Array.isArray(data?.detail)
        ? data.detail.map((x) => x.msg).join(", ")
        : data?.detail || "Request failed (" + res.status + ")",
    );
  return data;
}
const show = (v) => (typeof v === "string" ? v : (JSON.stringify(v) ?? "—"));
const money = (v) => (v == null ? "Unknown" : "$" + Number(v));
function Grid({ table, inspect, tag }) {
  const [top, setTop] = useState(0);
  const start = Math.max(0, Math.floor(top / 36) - 6);
  const { fields, columns, rows } = table;
  const end = Math.min(rows.length, start + 44);
  return (
    <div className="grid" onScroll={(e) => setTop(e.currentTarget.scrollTop)}>
      <table aria-label={table.name} aria-rowcount={rows.length + 1}>
        <thead>
          <tr>
            <th className="rowNum" aria-label="Row number">
              #
            </th>
            {fields.map((f) => (
              <th key={f}>
                <span>
                  <Icon name="text" />
                  {f}
                </span>
              </th>
            ))}
            <th>
              <span>
                <Icon name="tag" />
                Segments
              </span>
            </th>
            {columns.map((c) => (
              <th key={c.id} title={c.kind}>
                <span className="computed">
                  <Icon name={c.kind === "research" ? "search" : "formula"} />
                  {c.name}
                </span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr aria-hidden>
            <td style={{ height: start * 36, padding: 0, border: 0 }} />
          </tr>
          {rows.slice(start, end).map((row, i) => (
            <tr key={row.id} aria-rowindex={start + i + 2}>
              <td className="rowNum">{start + i + 1}</td>
              {fields.map((f) => (
                <td key={f} title={row.inputs[f]}>
                  {row.inputs[f]}
                </td>
              ))}
              <td>
                <button className="tag" onClick={() => tag(row)}>
                  {!row.tags.length && <Icon name="plus" />}
                  {row.tags.join(", ") || "Add tag"}
                </button>
              </td>
              {columns.map((c) => (
                <td key={c.id}>
                  <button onClick={() => inspect(row, c)}>
                    <span
                      className={
                        typeof row.values[c.id] === "boolean"
                          ? row.values[c.id]
                            ? "positive"
                            : "negative"
                          : "reading"
                      }
                    >
                      {show(row.values[c.id])}
                    </span>
                  </button>
                </td>
              ))}
            </tr>
          ))}
          <tr aria-hidden>
            <td
              style={{
                height: (rows.length - end) * 36,
                padding: 0,
                border: 0,
              }}
            />
          </tr>
        </tbody>
      </table>
    </div>
  );
}

function Upload({ act, open }) {
  const [csv, setCSV] = useState("");
  const [headers, setHeaders] = useState([]);
  async function choose(file) {
    if (!file) return;
    setHeaders([]);
    const csv_text = await file.text();
    setHeaders(await api("/csv/headers", { csv_text }));
    setCSV(csv_text);
  }
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        const mapping = Object.fromEntries(
          headers.map((h, i) => [h, form.get("f" + i)]).filter(([, v]) => v),
        );
        act(async () =>
          open(
            (
              await api("/tables/import", {
                csv_text: csv,
                name: form.get("name"),
                mapping,
                row_key_field: mapping[form.get("key")] || "",
                key_type: form.get("kind"),
              })
            ).table_id,
          ),
        );
      }}
    >
      <h2>Import CSV</h2>
      <label>
        CSV file
        <input
          type="file"
          required
          accept=".csv"
          onChange={(e) => act(() => choose(e.target.files[0]))}
        />
      </label>
      {!!headers.length && (
        <>
          <label>
            Table name
            <input required name="name" defaultValue="Companies" />
          </label>
          <label>
            Row key
            <select
              name="key"
              defaultValue={headers.find((h) => /domain|site/i.test(h))}
            >
              {headers.map((h) => (
                <option key={h}>{h}</option>
              ))}
            </select>
          </label>
          <label>
            Key type
            <select name="kind">
              <option>domain</option>
              <option>text</option>
            </select>
          </label>
          <p>Map each header to a field. Clear it to skip.</p>
          {headers.map((h, i) => (
            <label key={i}>
              {h}
              <input
                name={"f" + i}
                defaultValue={h.trim().toLowerCase().replace(/\W+/g, "_")}
              />
            </label>
          ))}
          <button>Import rows</button>
        </>
      )}
    </form>
  );
}
function Keys({ act, keys, refresh }) {
  return (
    <section className="keys">
      <h2>Provider keys</h2>
      {keys.map((k) => (
        <p key={k.id}>
          {k.provider} {k.masked}{" "}
          <button
            onClick={() =>
              confirm("Delete " + k.provider + " key?") &&
              act(async () => {
                await api("/keys/" + k.id, null, "DELETE");
                await refresh();
              })
            }
          >
            Delete
          </button>
        </p>
      ))}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          act(async () => {
            await api("/keys", Object.fromEntries(new FormData(form)));
            form.reset();
            await refresh();
          });
        }}
      >
        <label>
          Provider
          <select name="provider">
            {["openai", "anthropic", "serper", "pdl"].map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
        </label>
        <label>
          API key
          <input required type="password" name="key" autoComplete="off" />
        </label>
        <button>Save key</button>
      </form>
    </section>
  );
}
function ColumnForm({ table, save, simulate, propose }) {
  const [type, setType] = useState(simulate ? "formula" : "research");
  const [formula, setFormula] = useState("");
  const [phrase, setPhrase] = useState("");
  const research = type === "research";
  const [target, setTarget] = useState(
    table.columns.find((c) => c.kind === "reasoning")?.name || "",
  );
  const [source, setSource] = useState("input");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const data = Object.fromEntries(new FormData(e.currentTarget));
        if (data.depends_on)
          data.depends_on = data.depends_on.split(",").map((v) => v.trim());
        if (!data.model) delete data.model;
        if (!data.provider) delete data.provider;
        save(research ? "research" : "reasoning", data);
      }}
    >
      <h2>{simulate ? "Simulate a change" : "Add column"}</h2>
      {simulate ? (
        <label>
          Criterion
          <select
            name="name"
            required
            value={target}
            onChange={(e) => setTarget(e.target.value)}
          >
            {table.columns
              .filter((c) => c.kind === "reasoning")
              .map((c) => (
                <option key={c.id}>{c.name}</option>
              ))}
          </select>
        </label>
      ) : (
        <label>
          Column name
          <input required name="name" placeholder="employees" />
        </label>
      )}
      <label>
        Method
        <select value={type} onChange={(e) => setType(e.target.value)}>
          {!simulate && <option value="research">Research</option>}
          <option value="formula">Formula</option>
          <option value="judgement">Model judgement</option>
        </select>
      </label>
      {research && (
        <>
          <label>
            Source
            <select
              name="source"
              value={source}
              onChange={(e) => setSource(e.target.value)}
            >
              <option value="input">Imported field</option>
              <option value="web">Web</option>
              <option value="pdl">People Data Labs</option>
            </select>
          </label>
          <label>
            Input field
            <select name="input_field">
              {table.fields.map((f) => (
                <option key={f}>{f}</option>
              ))}
            </select>
          </label>
        </>
      )}
      {type === "formula" ? (
        <>
          {simulate && (
            <label>
              Describe a threshold
              <input
                value={phrase}
                placeholder="at least 500 employees"
                onChange={(e) => setPhrase(e.target.value)}
              />
              <button
                type="button"
                onClick={() => propose(target, phrase, setFormula)}
              >
                Suggest formula
              </button>
            </label>
          )}
          <label>
            Formula
            <input
              name="formula"
              required
              placeholder="employees >= 200"
              value={formula}
              onChange={(e) => setFormula(e.target.value)}
            />
          </label>
        </>
      ) : (
        <>
          <label>
            Question
            <input name="prompt" required placeholder="How many employees?" />
          </label>
          {!research && (
            <label>
              Fact columns, comma separated
              <input name="depends_on" required placeholder="employees" />
            </label>
          )}
          {(!research || source === "web") && (
            <>
              <label>
                Provider
                <select name="provider">
                  <option value="">Configured default</option>
                  <option>openai</option>
                  <option>anthropic</option>
                </select>
              </label>
              <label>
                Model
                <input name="model" placeholder="Configured default" />
              </label>
            </>
          )}
        </>
      )}
      {simulate && (
        <label>
          Scenario name
          <input required name="scenario" placeholder="Larger companies" />
        </label>
      )}
      <button>{simulate ? "Confirm and preview" : "Add column"}</button>
    </form>
  );
}
function Scenario({ result, change }) {
  const { name, summary: s, rows, status, spec } = result;
  const [segment, setSegment] = useState("");
  const [filter, setFilter] = useState("dropped");
  const [limit, setLimit] = useState(30);
  const changed = rows.filter((r) => r.change === filter);
  return (
    <article>
      <h3>
        {name} <small>{status}</small>
      </h3>
      <p>
        {spec.formula || spec.prompt}{" "}
        {Object.keys(result.params).length > 0 && show(result.params)}
      </p>
      <div className="qualified">
        Qualified{" "}
        <b>
          {s.before} → {s.after}
        </b>{" "}
        of {s.total}
      </div>
      <dl className="stats">
        {[
          [s.kept, "kept"],
          [s.new, "new"],
          [s.dropped, "dropped"],
          [s.refresh, "need research"],
        ].map(([n, k]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{n}</dd>
          </div>
        ))}
      </dl>
      <dl className="costs">
        {[
          ["Evidence reused", s.reused_pct + "%"],
          ["Formula", money(s.formula_cost)],
          ["Replay", money(s.replay_cost)],
          ["Refresh", money(s.refresh_cost)],
          ["Estimated remaining", money(s.refresh_estimate)],
        ].map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      {status === "draft" ? (
        s.refresh ? (
          <button onClick={() => change("refresh")}>
            Refresh missing facts
          </button>
        ) : (
          <>
            <label>
              Segment
              <input
                value={segment}
                placeholder="All rows"
                onChange={(e) => setSegment(e.target.value)}
              />
            </label>
            <button onClick={() => change("apply", segment)}>
              Apply {segment || "to all"}
            </button>
          </>
        )
      ) : (
        <button onClick={() => change("undo")}>Undo</button>
      )}
      <hr />
      <label>
        Show
        <select
          value={filter}
          onChange={(e) => {
            setFilter(e.target.value);
            setLimit(30);
          }}
        >
          {["dropped", "new", "refresh", "kept", "out"].map((k) => (
            <option key={k}>{k}</option>
          ))}
        </select>
      </label>
      {changed.slice(0, limit).map((r) => (
        <p className="diff" key={r.row_id}>
          <strong>{r.key}</strong>
          <span>{r.criterion}</span>
          <span>
            {Object.entries(r.facts)
              .map(([k, v]) => k + " = " + show(v))
              .join(", ")}
          </span>
          {r.missing.length
            ? "Missing " + r.missing.join(", ")
            : show(r.before) + " → " + show(r.after)}
        </p>
      ))}
      {changed.length > limit && (
        <button onClick={() => setLimit(limit + 30)}>Show more</button>
      )}
    </article>
  );
}
function History({ cell, close }) {
  const ref = useRef();
  useEffect(() => {
    ref.current.showModal();
  }, []);
  return (
    <dialog aria-label={cell.title} ref={ref} onClose={close}>
      <button className="close" onClick={() => ref.current.close()}>
        <Icon name="close" />
        Close
      </button>
      <h2>{cell.title}</h2>
      {!cell.history.length && <p>No results yet</p>}
      {cell.history.map((h) => (
        <article key={h.id}>
          <h3>
            <small>{h.current ? "Current" : "Past"}</small> {show(h.value)}
          </h3>
          <p className="meta">
            <time>{new Date(h.date).toLocaleString()}</time>
            <span>{h.mode}</span>
            <span>{h.model || "No model"}</span>
            <span>{money(h.cost)}</span>
            {h.scenario && <span>Scenario {h.scenario}</span>}
          </p>
          {h.evidence.map((e, i) => (
            <blockquote key={i}>
              {/^https?:\/\//i.test(e.url) ? (
                <a href={e.url} target="_blank" rel="noreferrer">
                  {e.url}
                </a>
              ) : (
                e.url
              )}
              <p>{e.quote}</p>
            </blockquote>
          ))}
        </article>
      ))}
    </dialog>
  );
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
    [results, setResults] = useState([]);
  const [budget, setBudget] = useState("0"),
    [each, setEach] = useState("0");
  const base = "/tables/" + id,
    run = table?.run;
  async function act(fn) {
    setError("");
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function open(next) {
    const list = await api("/tables");
    const selected = next || list[0]?.id;
    const data = selected ? await api("/tables/" + selected) : null;
    setTables(list);
    setId(selected || "");
    setTable(data);
    setPage(selected ? "Grid" : "Import");
    setResults([]);
    setBudget(
      Number(data?.run?.budget) === 0 ? "0" : (data?.run?.budget ?? "0"),
    );
    setEach(data?.run?.cell_budget ?? "0");
  }
  async function update() {
    setTable(await api(base));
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
          const data = await api(base);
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
  function control(action) {
    act(async () => {
      await api(
        action === "start" ? base + "/runs" : "/runs/" + run.id + "/" + action,
        action === "stop" ? {} : limits,
      );
      await update();
    });
  }
  function save(kind, data) {
    act(async () => {
      if (page === "Simulate") {
        const { scenario, ...criterion } = data;
        setResults([
          await api(base + "/simulate", { name: scenario, criterion, budget }),
        ]);
      } else {
        await api(base + "/" + kind, data);
        setPage("Grid");
      }
      await update();
    });
  }
  return (
    <main>
      <header>
        <Brand />
        {!!tables.length && (
          <select
            aria-label="Table"
            value={id}
            onChange={(e) => act(() => open(+e.target.value))}
          >
            {tables.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name} (#{t.id})
              </option>
            ))}
          </select>
        )}
        <nav>
          {[...(id ? ["Grid", "Simulate"] : []), "Import", "Keys"].map((p) => (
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
              <Icon
                name={
                  {
                    Grid: "grid",
                    Simulate: "simulate",
                    Import: "upload",
                    Keys: "key",
                  }[p]
                }
              />
              {p}
            </button>
          ))}
        </nav>
        <ThemeSwitch />
      </header>
      {error && <p role="alert">{error}</p>}
      {busy && (
        <p className="working" role="status">
          Working…
        </p>
      )}
      <fieldset disabled={busy}>
        {table && !["Import", "Keys"].includes(page) && (
          <div className="heading">
            <h2>{table.name}</h2>
            <span className="quantity">{table.rows.length} rows</span>
            <div className="actions">
              <a className="btn" href={"/api" + base + "/export"}>
                <Icon name="download" />
                Export CSV
              </a>
              <button
                type="button"
                aria-pressed={page === "Add column"}
                onClick={() => {
                  setPage("Add column");
                  setError("");
                }}
              >
                <Icon name="plus" />
                Add column
              </button>
            </div>
          </div>
        )}
        {table && page !== "Keys" && page !== "Import" && (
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
                {run?.status === "running" ? (
                  <button className="primary" onClick={() => control("stop")}>
                    Stop
                  </button>
                ) : (
                  <button className="primary" onClick={() => control("start")}>
                    <Icon name="start" />
                    Start run
                  </button>
                )}
                {["paused", "stopped"].includes(run?.status) && (
                  <button onClick={() => control("resume")}>Resume</button>
                )}
                {run && (
                  <div className="run" role="status">
                    <strong>
                      {run.status} {run.reason}
                    </strong>
                    <progress
                      aria-label="Run progress"
                      value={
                        run.done + run.skipped + run.failed + run.unsupported
                      }
                      max={run.total || 1}
                    />
                    <span>
                      {run.done + run.skipped + run.failed + run.unsupported}/
                      {run.total}
                    </span>
                    <span>{run.failed} failed</span>
                    <span>{run.unsupported} unsupported</span>
                    <span>{money(run.spent)} spent</span>
                    <span>{money(run.reserved || 0)} reserved</span>
                  </div>
                )}
              </>
            )}
          </div>
        )}
        {page === "Grid" && table && (
          <>
            <Grid
              key={id}
              table={table}
              inspect={(row, c) =>
                act(async () =>
                  setCell({
                    title: c.name + " / row " + row.id,
                    history: await api(base + "/cells/" + row.id + "/" + c.id),
                  }),
                )
              }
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
        {page === "Keys" && (
          <Keys act={act} keys={keys} refresh={refreshKeys} />
        )}
        {page === "Import" && <Upload act={act} open={open} />}
        {table && ["Add column", "Simulate"].includes(page) && (
          <ColumnForm
            key={page}
            table={table}
            save={save}
            simulate={page === "Simulate"}
            propose={(column, text, accept) =>
              act(async () =>
                accept(
                  (await api(base + "/propose", { column, text })).formula,
                ),
              )
            }
          />
        )}
        {page === "Simulate" && table && (
          <>
            {!!table.scenarios.length && (
              <form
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
                    {s.name} ({s.status})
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
      {cell && <History cell={cell} close={() => setCell(null)} />}
    </main>
  );
}
