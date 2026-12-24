# Editing rows and reviewing duplicates

Start at `/v1/tables/{id}/rows`. Each operation applies to one workspace table.
Stop running work before editing. To change an input, PATCH `/{row_id}` with
`{"inputs":{"location":"London"}}`. Omitted fields are untouched. A changed
row key must be unique after the same normalization used on import. For
calculated answers use the existing cell correction endpoint.

GET `/duplicates?field=website&match=domain` returns groups such as
`[{"key":"example.org","row_ids":[12,18]}]`, paged by group. Domain mode
matches bare domains and homepages only. Default text matching trims outer
whitespace and ignores case. Both skip blank values.

POST `/merge/preview` with the selected rows and the ID to keep.

```json
{"field":"website","match":"domain","row_ids":[12,18],"keep_id":12}
```

Show the proposed `inputs`, `tags`, `conflicts`, `remove_ids` and
`discarded_cells` before asking the user to confirm. The chosen row keeps
its key, nonblank inputs, answers and history. Other rows fill missing inputs
in ascending ID order and contribute segment tags. Conflicts list other
nonblank values. Edit the chosen row first to prefer a different value.

POST the same request plus the returned `approval` string to `/merge`.
An intervening edit to inputs, tags or live answers requires a new preview.
The response includes `keep_id` and the number `deleted`.

For direct deletion, POST `/delete` with `{"row_ids":[12,18]}`. Confirm the
selection in the UI before sending. Both operations accept at most 500
distinct IDs and remove the discarded rows' local results, evidence and
queued mail. They retain workspace company memory and spending records.
Pre-existing report and share snapshots are separate. Run the kept row
again to update calculated answers after input changes.
