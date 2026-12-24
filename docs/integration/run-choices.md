# Choosing run scope

Use the same selection in `POST /v1/tables/{id}/runs/estimate` and
`POST /v1/tables/{id}/runs`. Add `budget` and `cell_budget` when starting.
For example, select up to ten blank cells in column 28 where column 14
has a positive answer backed by no flagged evidence.

```json
{
  "first": 10,
  "only": "blank",
  "column_ids": [28],
  "run_if": [
    {"column_id": 14, "op": "eq", "value": true},
    {"column_id": 14, "op": "proven"}
  ]
}
```

- Use `row_ids` for a specific selection. As before, omitting the list or
  passing an empty list means all rows. Omit `column_ids` to target all columns.
- `run_if` accepts the [table filter rules](table-views.md). Every condition
  must match current inputs or answers when the request is evaluated.
- `only` defaults to `all`. With `blank` or `failed`, each cell is checked
  separately. A value of zero or false is filled. A failed job is eligible
  for retry even if an older answer is visible. A pending job is never a
  failure. A retry also runs blank rules in scope that depend on the retried
  facts on that row. Pinned corrections remain in place.
- `first` takes the first matching rows in ascending row ID order. It differs
  from `sample_size`, which controls early stopping. With no matches, zero
  cells run. A resumed run keeps the original selection.
- A run pauses with `early stop` when too much of a column's sample fails.
  Columns that cost nothing (imported fields, calculations and formula rules)
  never cause it.

An estimate returns `rows`, `cells`, `memory_hits`, `estimated_cost` and
`unpriced_cells`. The cell count includes selected prerequisites and local
skips. In blank or failed mode only prerequisites matching that state are
queued for the corresponding rows. Missing required facts can leave a formula
unsupported. A null estimated cost means part of the total is unknown.
Model judgements count too. When no charges have been observed for a
provider and model, the estimate uses configured prices for 1,000 input
and 250 output tokens per call and includes `rough: true`. Show this as a
rough estimate. Legacy charges without a model are excluded. Current answers
and user corrections are free.

Estimates do not reserve funds. Changes between estimate and start can change
the selection. Run `total` is the actual number of selected cells.

## Saved run condition

PATCH `/v1/tables/{id}/columns/{column_id}` with
`{"run_if":"{{employees}} >= 50 and {{qualified}}"}` to save a condition.
Use calculated-column syntax and reference inputs or answers with double
braces. Send `{"run_if":null}` to remove it. GET the table's `/columns` to
read the condition. Renaming a referenced column updates the formula.

This is separate from the run request's row filters. Manual, scheduled
and automatic runs wait for the referenced columns. Only boolean true
runs the cell. False or missing values skip it for free and leave its
previous result intact. Prerequisites have their own costs. Estimates
use current answers, so a prerequisite refreshed during a run can change
the final cost.
