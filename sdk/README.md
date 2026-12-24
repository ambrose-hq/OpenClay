# Open Prospect TypeScript client

Use Node 22 or later. Run `npm ci` and `npm test` in this directory to compile
the client, type-check [the example](example.ts) and run its HTTP contract test.
There are no runtime dependencies.

```ts
import { OpenClay } from "./dist/index.js";
const client = new OpenClay(origin, workspaceToken);
const tables = await client.tables({ limit: 20 });
```

Pass the API origin without `/v1`. Supply a workspace key from your server's
credential store. Keep it out of browser code. The example creates a table
and queues a zero-budget run, so use a test workspace with a running worker.
The client throws on HTTP errors and never retries writes automatically.

Licensed under [Apache 2.0](LICENSE). The rest of the repository uses a different licence.

## Read, estimate and run

The [Ask response](../docs/integration/ask.md) includes a query you can use
in a [saved view](../docs/integration/table-views.md). Ask may spend up to the
specified budget. Estimating a run is free.

```ts
const answer = await client.askTable(id, {question: "Which companies are in London?", budget: "0.05"});
if (answer.plan.answer === "list") {
  const view = await client.saveView(id, {name: "London", query: answer.query});
  const grid = await client.table(id, {view_id: view.id, limit: 10});
  if (grid.rows.length) {
    const selection = {row_ids: grid.rows.map(row => row.id), only: "blank"} as const;
    const estimate = await client.estimateRun(id, selection);
    if (estimate.estimated_cost !== null && Number(estimate.estimated_cost) === 0) {
      await client.startRun(id, {...selection, budget: "0", cell_budget: "0"});
    }
  }
}
```

Use an owner access key with `importCRM("hubspot", {name: "Companies"})` or
`importCRM("salesforce", {table_id: id})`. The client follows every cursor,
returns total insertions and updates, and stops on errors. Repeat a failed
import with the saved table ID to refresh existing rows.

Show the user the result of `previewRowMerge` before passing the same selection
and its approval token to `mergeRows`. Confirm the selected IDs before calling
`deleteRows(id, rowIds, true)`. For `deleteColumn`, the third argument is the
exact current column name confirmed by the user. Check `columnDependencies`
first.
