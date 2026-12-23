# Sharing accounts by invitation

The receiving workspace owner requests a code with
`POST /v1/account-shares/invites` in an owner session. Send the returned
`invite_code` privately to the sending owner. The code expires after 24 hours.
Requesting a new code replaces the previous one.

The sender calls `POST /v1/account-shares` with the code and selected accounts.

```json
{"table_id": 14, "row_ids": [3, 4], "column_ids": [8], "invite_code": "<recipient code>"}
```

The API no longer accepts a workspace number. One successful offer consumes
the code. The response includes `includes_contacts` to flag offers that
include a contact column. Check the selected columns before sending, since
contacts can include personal names and work email addresses.

Owners list offers with `GET /v1/account-shares`. The receiving owner still
accepts via `POST /v1/account-shares/{id}/accept`. Until then the recipient
cannot read the snapshot. Either owner can withdraw with
`DELETE /v1/account-shares/{id}`.
