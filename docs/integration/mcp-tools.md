# MCP tools

The same operations are available as MCP tools, CLI commands
(`python -m clients <name-with-dashes>`) and HTTP routes. Money values are
strings in US dollars. A budget of `"0"` means the run can't spend anything:
it can only use stored facts and formulas.

| Tool | Arguments | Returns |
|---|---|---|
| `create_table` | `name`, `row_key_field`, `key_type` (`domain` or `text`), `fields` | the new table's ID |
| `import_csv` | `csv_text`, `mapping` (CSV header to field), `row_key_field`, optional `table_id`, `name`, `key_type` | `table_id`, `inserted`, `duplicate_lines`, `invalid_rows` |
| `add_column` | `table_id`, `kind` (`research` or `reasoning`), `definition` | the column with its version |
| `run` | `table_id`, `budget`, `cell_budget` | the run: `id`, `status`, `done`, `spent` |
| `status` | `run_id` | progress, spend, pause reason, and any cell conflicts |
| `simulate` | `table_id`, `name`, `criterion`, `budget` | a scenario with `summary` (before, after, kept, new, dropped, cost) and per-row details |
| `compare` | `ids` (two or more scenario IDs) | the scenarios side by side |
| `apply` | `scenario_id`, optional `segment` | `rows` changed. With `segment`, the rule is saved for that segment's future runs |
| `export` | `table_id` | CSV text |
| `list_runs` | `table_id` | the table's runs, newest first, and whether each can be compared |
| `explain_change` | `table_id`, `before_run_id`, `after_run_id`, `column_id`, optional `metric` (`passed` or `filled`) | before and after counts, the rows that changed, and the smallest set of rule changes that explains them |
| `push_hubspot` | `table_id`, `mapping` (column name to HubSpot property), optional `domain_field`, `only` (a yes/no column), `create_properties` | counts of `updated` and `created` companies, plus any properties it created |
| `push_salesforce` | `table_id`, `mapping` (column name to Account field), optional `domain_field`, `only` | counts of `updated` and `created` accounts, plus any `failed` rows |
| `notify_slack` | `table_id`, optional `only`, `show` (columns to include) | `posted` |
| `create_client` | `name`, `monthly_cap` | the client workspace and its first access key, shown once |
| `list_clients` | none | your client workspaces with their caps |
| `set_client_cap` | `client_id`, `monthly_cap` | the client with its new cap |
| `client_usage` | `client_id`, optional `month` (`YYYY-MM`) | spend and open reservations by column and provider |
| `set_test_mode` | `enabled` | the workspace's test mode setting |
| `add_webhook` | `url` (public HTTPS), `events` | the webhook and its signing secret, shown once |
| `list_webhooks` | none | the workspace's webhooks, without secrets |

The client tools are for partners: an owner key in the parent workspace manages
clients, and each client's own key does that client's work. Paid calls stop when
a client reaches its monthly cap. Runs pause with the reason `monthly cap`.

The CRM and Slack tools use the connection a workspace owner saved under
`PUT /v1/integrations/{hubspot|salesforce|slack}`. Any member can push, but
only owners can see or change a connection, and they only ever see it masked.

## Column definitions

**Research** (it finds a fact per row):
```json
{"name": "employees", "prompt": "Employee count", "source": "pdl", "input_field": "domain"}
```
`source` is `web` (search, read pages, extract with a model, quote the source),
`pdl` (People Data Labs), or `input` (a value already in the row). Set
`value_type` (`number`, `bool`, `string`, `date` or `list`) when the question is
ambiguous. For example, "What funding stage…" should be `string`.

**Reasoning** (it decides per row from facts that are already stored):
```json
{"name": "fit", "formula": "employees >= threshold", "params": {"threshold": 200}}
{"name": "saas", "prompt": "Is this a growth-stage software company?", "depends_on": ["industry", "stage"]}
```
Formulas cost nothing to rerun, so tweak thresholds with `simulate` before you `apply`.

## Errors

Every tool error carries the HTTP status and a short message:
- `401`: the access key is missing, unknown or revoked.
- `404`: not found in your workspace. Other workspaces' records are never revealed.
- `409`: a conflict, such as conflicting segment rules or a run already in progress.
- `422`: invalid input.
