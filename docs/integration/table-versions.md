# Copy and restore

POST `/v1/tables/{id}/copy` with `{"name":"People copy"}` to copy the
column definitions and layout into an empty table. Add `include_rows: true`
to bring inputs and tags. Also set `include_answers: true` for the latest
answers, including corrections and supporting evidence. The response gives
the new `table_id`.

GET `/v1/tables/{id}/versions` returns the newest ten versions, plus up to ten
saved before rows arrived through the receiving link (one a day at most), each with
an `id`, `reason`, `created_at` and `actor`. A version captures the state
before a column or row deletion, duplicate merge, recipe or condition change,
or an import of at least 100 distinct valid keys into an existing table.
Deleting the table removes its versions.

POST `/v1/tables/{id}/versions/{version_id}/restore` with a new `name`.
Restoring always creates a new table with its own rows, answers and proof.
No provider is contacted. A completed, zero-cost archive record owns the
copied proof because each evidence row needs a run in the same table.
It never queues work. Corrections are pinned without their previous history.

Copies and restored tables have no active schedules, incoming tokens, automatic
runs, Google Sheets links, CRM connections or outbound messages. Input values
such as a CRM record ID remain ordinary data.

## Removing saved data

DELETE `/v1/tables/{id}/versions/{version_id}` permanently deletes just that
version and its stored data. Success returns 204. The current table and
other versions stay intact. Only a workspace owner can do this, not an agent.

POST `/v1/tables/{id}/rows/delete` with `{"row_ids":[42],"permanent":true}`
to delete the selected rows without an undo snapshot and remove their inputs,
answers and proof from all retained versions of this table, and from accounts
shared from it with other workspaces. Only a workspace owner can do this, not an
agent. The original row ID
also works after a normal deletion if a version still contains it. An unknown
ID rejects the whole request. Omitting `permanent` keeps the usual undo option.

This operation is scoped to that table and those row IDs. Separately copied
or restored tables, other rows and shared company facts have their own data.
