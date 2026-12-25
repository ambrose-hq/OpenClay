# Receiving rows

An owner session can PUT `/v1/tables/{id}/incoming` with
`{"mapping":{"site":"domain","size":"employees"}}`. Include the row key.
The response gives a relative `path` and a one-time display of the `token`.
GET returns only the path and mapping. PUT rotates the token, DELETE revokes it.

POST one JSON object or an array to that path with `Authorization: Bearer <token>`.
Send an optional `Idempotency-Key` of up to 160 characters. Identical retries
within 24 hours return 204. Reusing the key for different data returns 409.
The token cannot read rows or change settings. Success always returns 204.
Mapped scalar fields update by row key. Missing fields are preserved.
During a run, new keys are inserted immediately. Updates to existing rows
wait in the database until the table is idle. Later updates take precedence
for the fields they supply. The worker applies these changes even when
automatic runs are off.

Limit each request to 500 objects and 1,000,000 bytes. Each API process allows
60 requests per minute per token and 120 per minute per client IP.

## Automatic runs

Off by default. Owners can PUT `/v1/tables/{id}/auto-run` with
`{"column_ids":[18],"daily_budget":"5","cell_budget":"0.25"}`.
GET returns the settings or null. DELETE disables new runs and clears the
waiting list. The worker picks up newly inserted rows in batches of 500.
Existing rows and updates are excluded. The saved provider mode must match.

Provider reservations and settled charges across automatic runs count
against the table's UTC daily budget and any workspace monthly cap.
If an automatic run reaches its daily limit, it waits until the ledger has
room for the next charge, normally at midnight UTC. Later arrivals wait
behind that run. An explicit stop prevents automatic resumption. Other
pause reasons still require the usual run controls.

A selected column reports `auto_run: true` in its dependencies. Removing
it returns 409 until the selection changes or automatic runs are disabled.
If an invalid selection forces the worker to disable the feature, GET
`/auto-run` returns `enabled: false` and a `reason`. A deliberate DELETE
clears that message.
