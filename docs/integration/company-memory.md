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
A pinned cell stays pinned in its own table.

POST `/v1/tables/{table_id}/runs/estimate` with optional `column_ids`,
`row_ids`, `max_age_days` and `refresh_before`. The response reports
`memory_hits`, `estimated_cost`, `unpriced_cells` and `rows`. Fixed-rate
waterfalls assume every step is needed. Unknown prices produce a null total.
Only an actual run reserves money. The run report counts `memory_hits`.
A reused answer's history includes `change.memory` and retains the original
source, quote, and observation date. A preview can use that evidence without
changing the live table until Apply.

GET `/v1/companies/{domain}` returns current facts and the saved note.
An owner session can DELETE `/v1/companies/{domain}/memory` to forget stored
facts in both test and paid modes. This leaves original table answers and
separately saved notes intact. Deleting a table leaves company memory intact.
Contact lookup and direct input copies never populate it.
