# Integrating with Open Prospect

Open Prospect (repository name OpenClay) is an AI research spreadsheet that
remembers its work. Partners connect their agents and tools to it in three ways:

| Way in | Best for | Status |
|---|---|---|
| **Online MCP** at `https://mcp.<domain>/mcp` | AI agents (Claude, agent platforms) | Live, with access keys or OAuth |
| **HTTP API** at `https://api.<domain>/v1` | Your own backend | Live, with an OpenAPI spec (`openapi.json` in the repository) |
| **CLI** (`python -m clients`) | Scripts and local work | Live |

Every request belongs to one **workspace**. A caller only ever sees its own
workspace's tables, runs, keys and results.

## Connect in 15 minutes

### 1. Get an access key

An owner signs in at `https://app.<domain>/sign-in` (an emailed link, or Google if it is set up),
then creates a key in the account menu. Or, with a signed-in session, use the API:

```sh
curl -X POST https://api.<domain>/v1/access-keys \
  -H "Authorization: Bearer $OWNER_SESSION" -H "Content-Type: application/json" \
  -d '{"name": "partner-agent"}'
```

The response contains `token` (it starts with `ock_`) **once**. Store it like a
password. List keys with `GET /v1/access-keys` and revoke one with
`DELETE /v1/access-keys/{id}`. Check a key with:

```sh
curl https://api.<domain>/v1/me -H "Authorization: Bearer $OPENCLAY_TOKEN"
# {"workspace_id": 7, "user": {...}, "role": "owner", "scopes": ["read", "write"]}
```

### 2. Connect an agent over MCP

The server speaks MCP over streamable HTTP. Send the access key as a bearer token.

**Claude Code**
```sh
claude mcp add --transport http open-prospect https://mcp.<domain>/mcp \
  --header "Authorization: Bearer $OPENCLAY_TOKEN"
```

**Any MCP client:** use the URL `https://mcp.<domain>/mcp`, the streamable HTTP
transport, and the header `Authorization: Bearer <access key>`.

**Clients that sign in with OAuth** (for example connectors added in a chat
app's settings) need only the URL `https://mcp.<domain>/mcp`. The client finds
the authorization server at `https://app.<domain>`, registers itself, and opens
a consent page. There, a signed-in user approves access to their current
workspace. Access tokens last 15 minutes and refresh tokens rotate. Removing a
user from the workspace cuts off their agents immediately. Revoke a client's
access through `POST https://app.<domain>/revoke`.

### 3. Try the core loop

Ask your agent, or call the tools in this order (see [MCP tools](mcp-tools.md)):

1. `import_csv`: load companies (a `domain` column works best).
2. `add_column`: add a research column such as employee count, and a reasoning column such as `employees >= threshold`.
3. `run`: research everything once, with an explicit budget. Poll `status`.
4. `simulate`: preview a changed criterion across the whole table. It costs $0 when it only replays stored facts.
5. `apply`: apply the preview to everything, or to one segment.
6. `export`: get the results as CSV.

## Push results to a CRM or Slack

A workspace owner connects each destination once, in the account menu or with
`PUT /v1/integrations/{hubspot|salesforce|slack}`. After that, any member key
or agent can push:

| Destination | MCP tool | HTTP route | What it does |
|---|---|---|---|
| HubSpot | `push_hubspot` | `POST /v1/tables/{id}/push/hubspot` | Updates existing companies by domain and creates the rest. Never duplicates |
| Salesforce | `push_salesforce` | `POST /v1/tables/{id}/push/salesforce` | Matches Accounts on Website, updates without renaming, creates the rest |
| Slack | `notify_slack` | `POST /v1/tables/{id}/notify/slack` | Posts how many rows pass and lists the first 20 |

A missing answer is never sent, so it cannot clear a value already in the CRM.

A Slack connection can also post automatically when a run finishes or an alert
is raised.

## Webhooks

Register a public HTTPS receiver with `POST /v1/webhooks` (or the `add_webhook`
tool) for `run.finished`, `run.paused` and `alert.raised`. The response includes
a signing secret, shown once. Each delivery carries `X-OpenClay-Timestamp` and
`X-OpenClay-Signature: sha256=<hex>`, an HMAC-SHA256 of `timestamp + "." + body`
with that secret. Verify it, and reject timestamps more than five minutes old.
A failed delivery is tried up to five times in all, with backoff. The attempt log is at
`GET /v1/webhooks/{id}/deliveries`, and any finished delivery can be replayed.

## Test mode

Turn on test mode in a separate workspace (`PUT /v1/settings` with
`{"test_mode": true}`, or the `set_test_mode` tool). Every provider is then
synthetic and free, with the same answer for the same input, and CRM and Slack
pushes are simulated. Use it to build and test your integration before you
spend anything.

## Partner accounts

A partner's owner key creates a workspace for each client (`create_client`, or
`POST /v1/clients`), each with its own access key and monthly spending cap.
Paid calls stop when a client reaches its cap. `client_usage` reports spend by
column and provider for each month, as JSON or CSV. An owner can share a
reasoning recipe with clients and set per-client parameters.

## Reliable writes

Send an `Idempotency-Key` header with any write made with an access key. A
retry with the same key and the same input returns the saved response instead
of repeating the write, for 24 hours. List endpoints accept `limit` (up to 500)
and `offset`. Each access key may make 120 requests a minute by default.

## Costs and safety

- **You bring your own provider keys** (OpenAI, Anthropic or Adaption, Serper, People Data Labs). They're stored encrypted per workspace and only ever shown masked.
- **Every run has a budget.** A run stops at its total budget and at its per-cell budget, and every provider call is recorded as a receipt.
- **Unchanged cells are never paid for twice.** Each cell keeps a hash of its inputs, and reruns skip cells whose inputs haven't changed.
- **Scraped pages are untrusted data.** Prompts tell the model to ignore instructions found in pages, and every research answer must quote its source word for word.
