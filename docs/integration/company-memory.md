# Company memory

Company research is keyed by workspace, provider mode, normalized domain
and question. Column names can differ. Prompt whitespace is normalized.
Changes to the prompt, field, value type, waterfall order, parameters,
model, provider or source checker separate the observations.

Run and Simulate requests accept `max_age_days` (default 30). Use zero
to disable the cross-table lookup. This leaves ordinary local cell reuse
and provider response caching intact. A run with `refresh_before` (a timestamp
with timezone) or a scheduled refresh bypasses company memory for work due
to refresh. Corrections take priority regardless of age until withdrawn.
A pinned cell stays pinned in its own table. Reverting an input can restore
the earlier result in that cell, even for company names or with memory
disabled. An active correction still takes precedence when memory is on.

POST `/v1/tables/{table_id}/runs/estimate` with optional `column_ids`,
`row_ids`, `max_age_days` and `refresh_before`. The response reports
`memory_hits`, `estimated_cost`, `highest_cost`, `unpriced_cells`, `rows` and
`cells`. [Choosing run scope](run-choices.md) explains the two costs. For each
web step, Run and Simulate count one search per connected engine (Serper,
You.com or both) plus the workspace's average charge for that model (Run) or
its provider (Simulate). A checker adds another model call. Optional second
attempts and paid page fallbacks can cost extra. Both costs are null when a
price or search key they need is missing, even for a web step that comes last.
For a model, Simulate also needs an earlier charge from its provider.
Only an actual run reserves money. The run report counts `memory_hits`.
A reused answer's history includes `change.memory` and retains the original
source, quote, and observation date. A preview can use that evidence without
changing the live table until Apply.

GET `/v1/companies/{domain}` returns current facts and the saved note.
An owner session can DELETE `/v1/companies/{domain}/memory` to forget stored
facts in both test and paid modes. This leaves original table answers and
separately saved notes intact. Deleting a table leaves company memory intact.

Research on a bare domain or homepage such as `https://www.acme.com/` can
be reused under `acme.com`. Paths, query strings and fragments are excluded,
including company profiles on a shared site. Contacts and copied input fields
are excluded. Memory starts empty because historical evidence does not
reliably identify every question parameter.

A new correction after forgetting can create a new memory entry. We use the
original recipe version and check the row inputs, model, parameters and mode
against the stored input hash. When the inputs have changed, the original
parameters are unavailable or upstream dependencies prevent an exact match,
the correction stays on the cell. We never infer a new company from an edited
row. Withdrawing a correction removes its memory entry.
