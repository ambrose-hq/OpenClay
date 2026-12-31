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

An estimate returns `rows`, `cells`, `memory_hits`, `estimated_cost`,
`highest_cost` and `unpriced_cells`. A column can have several services, and
stops at the first that answers. `estimated_cost` expects that to be the first
one with a saved key and a price. `highest_cost` counts every one it can use.
The cell count includes selected prerequisites and local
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

A run pauses with the reason `cell budget` when one paid step would take a cell
above `cell_budget`, and with `budget` when it would take the run above `budget`.
With a `cell_budget` of 0, no paid step can start.

## Why answers failed

GET `/v1/runs/{id}` counts the failed answers of a run by reason, such as
`"failures": {"no_key:openai": 3}`. The field is left out when there are none.
GET `/v1/tables/{id}/cells/{row_id}/{column_id}/last-try` tells how a cell's
last finished try ended, as `run_id`, `status` and `reason`. It is `null` when
the cell was never tried, or when it got its answer in another way since, such as
from a person or an applied preview.

A reason is a cause, usually followed by a service. Text from a service is never
part of it.

| Cause | Meaning |
|---|---|
| `no_key` | No key is saved. `no_key:search` stands for every web search service |
| `key_refused` | The service did not accept the key |
| `refused` | The service refused the request and does not say more |
| `no_credit` | No credit is left, or a spending limit is reached |
| `too_many` | Too many requests |
| `limit` | No credit left or too many requests. The service does not say which |
| `no_price` | The server has no price for the service in `OPENCLAY_PRICES` |
| `no_answer` | No usable answer came back. A request that the service cannot use, such as an unknown model name, counts too |
| `page` | Pages were found, but none could be read. The cell counts as `unsupported` |
| `other` | Anything else |

`http` is the service of an HTTP column. Two older reasons are sentences:
`conflicting segment rules` and `Could not process this value`. `conflicts` lists
those cells one by one. Failures from before reasons were saved have none.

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
