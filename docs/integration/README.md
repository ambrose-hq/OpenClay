# Integrating with Open Prospect

Open Prospect (repository name OpenClay) is an AI research spreadsheet that
remembers its work. Partners connect their agents and tools to it in three ways:

| Way in | Best for | Status |
|---|---|---|
| **Online MCP** at `https://mcp.<domain>/mcp` | AI agents (Claude, agent platforms) | Live, with access keys or OAuth |
| **HTTP API** at `https://api.<domain>` | Your own backend | Live. A versioned `/v1` API with an OpenAPI spec is coming |
| **CLI** (`python -m clients`) | Scripts and local work | Live |

Every request belongs to one **workspace**. A caller only ever sees its own
workspace's tables, runs, keys and results.

## Connect in 15 minutes

### 1. Get an access key

An owner signs in at `https://app.<domain>/sign-in` (Google or an emailed link),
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

These run from the CLI today with your own credentials. Per-workspace stored
credentials and API/MCP routes are coming.

| Tool | Command | What it does |
|---|---|---|
| HubSpot | `HUBSPOT_TOKEN=... python -m integrations.hubspot --table-id 1 --mapping '{"employees":"numberofemployees"}' --only fit` | Updates existing companies by domain and creates the rest. Never duplicates |
| Salesforce | `SALESFORCE_INSTANCE_URL=... SALESFORCE_TOKEN=... python -m integrations.salesforce --table-id 1 --mapping '{"employees":"NumberOfEmployees"}'` | Matches Accounts on Website, updates without renaming, creates the rest |
| Slack | `SLACK_WEBHOOK_URL=... python -m integrations.slack --table-id 1 --only fit --show employees` | Posts how many rows pass and lists the first 20 |

## Costs and safety

- **You bring your own provider keys** (OpenAI or Anthropic, Serper, People Data Labs). They're stored encrypted per workspace and only ever shown masked.
- **Every run has a budget.** A run stops at its total budget and at its per-cell budget, and every provider call is recorded as a receipt.
- **Unchanged cells are never paid for twice.** Each cell keeps a hash of its inputs, and reruns skip cells whose inputs haven't changed.
- **Scraped pages are untrusted data.** Prompts tell the model to ignore instructions found in pages, and every research answer must quote its source word for word.

## Coming next

- **Webhooks** for `run.finished`, `run.paused` and `alert.raised`, signed with HMAC.
- **Test mode:** a workspace with simulated providers, so you can build against the product for free.
- **Partner accounts:** one account creates and manages client workspaces, each with its own keys, spending cap and usage report.
- **The versioned `/v1` API,** with an OpenAPI spec, idempotency keys and pagination.
