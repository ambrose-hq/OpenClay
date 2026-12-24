# HTTP columns

An HTTP column calls any web API once per row and keeps one value from the
JSON reply, with the address and the value saved as its source.

```sh
curl -X POST https://api.<domain>/v1/tables/12/http \
  -H "Authorization: Bearer $OPENCLAY_TOKEN" -H "Content-Type: application/json" \
  -d '{
    "name": "staff",
    "url": "https://api.example.com/v1/companies?domain={{domain}}",
    "headers": {"X-Api-Key": "{{secret.example}}"},
    "path": "company.offices[0].staff",
    "value_type": "number"
  }'
```

| Field | Meaning |
|---|---|
| `url` | A public `https` address. `{{name}}` inserts an input field or another column. The website name itself must be fixed. |
| `method` | `GET` (default) or `POST`. |
| `headers` | Up to 20, with the same placeholders. |
| `body` | A JSON object or list for `POST`. A value that is only a placeholder keeps its type. |
| `path` | Where the value sits in the reply. Leave it empty to use the whole reply. |
| `value_type` | `string` (default), `number`, `bool`, `date` or `list`. |
| `cost` | What one call costs you, in dollars. It counts towards the run budget and the monthly cap. |

`PUT /v1/tables/{id}/http/{column_id}` replaces the request.

## Try it first

`POST /v1/tables/{id}/http/try` takes the same fields without `name`, plus a
`row_id`. It sends one real request and returns `status`, `reply` and the
`value` that `path` finds. Nothing is written to the table.

## Keys

Owners save a key with `PUT /v1/http-keys/{name}` and a body of
`{"host": "api.example.com", "key": "..."}`. Use it as `{{secret.name}}`.

- A key is encrypted and is only ever sent to its own `host`.
- Column settings, results, sources and saved replies never contain it.
- A key typed straight into a header, address or body is refused.
- Saving the same name again replaces the key in every column that uses it.

## What to expect

- Replies are reused for a day, so several columns can read different parts of
  one reply for one call.
- A row with a blank value for a placeholder is skipped without a call.
- `404` or a missing value leaves the cell without an answer. Any other error
  fails only that cell. `429` is retried after a pause.
- A `POST` can be sent twice if the worker stops mid-request. Use it for
  lookups, not for actions that must happen exactly once.
- Replies are limited to 500 KB and 20 seconds. Redirects are not followed.
- Test mode sends nothing and fills in sample values.
- Only a person signed in to the app can set up, change or try these columns, or
  import a recipe that has one. Access keys and agents can run them.
- Only an owner can set up, change or try a request that uses a saved key.
  Members can run the column.
- A try is sent once. If the website asks to slow down, try again later.
