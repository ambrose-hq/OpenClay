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
Retry after a running table becomes idle on 409.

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
A run that cannot afford a charge pauses. Resume through the standard run
controls when there is room in both budgets. Increasing the run budget
does not override either limit.
