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
| `simulate` | `table_id`, `name`, `criterion`, `budget`, optional `target_count` | a scenario with `summary` (before, after, kept, new, dropped, cost, `tipping_points` for each numeric threshold, and `options` to reach `target_count` when the result falls short) and per-row details |
| `compare` | `ids` (two or more scenario IDs) | the scenarios side by side |
| `apply` | `scenario_id`, optional `segment` | `rows` changed. With `segment`, the rule is saved for that segment's future runs |
| `export` | `table_id` | CSV text |
| `list_runs` | `table_id` | the table's runs, newest first, and whether each can be compared |
| `explain_change` | `table_id`, `before_run_id`, `after_run_id`, `column_id`, optional `metric` (`passed` or `filled`) | before and after counts, the rows that changed, and the smallest set of rule changes that explains them |
| `find_contacts` | `table_id`, `name`, `input_field` (the domain field), `role` (a job title), optional `providers` (`hunter`, `apollo`, in order), `limit` (1 to 5) | a column of named work contacts: name, title, work email, source and confidence. Start a `run` to fill it |
| `preview_company_search` | at least one of `industry`, `location`, `employees_min`, `employees_max`, `funding_min`, `funding_max`; optional `page`, `limit` (up to 100) | `max_cost`, `max_rows` and a `preview_id`. Nothing is spent |
| `build_company_list` | `search` (the same filters), `preview_id`, `budget`, optional `name` or a domain-keyed `table_id` to append | `table_id`, `inserted`, `skipped`, `cost` |
| `schedule_refresh` | `table_id`, `frequency` (`daily` or `weekly`), `budget`, optional `cell_budget`, `column_ids`, `alert_if` (such as `new > old`) | the schedule and its next run time (UTC) |
| `cancel_schedule` | `table_id` | nothing; past runs are kept |
| `list_alerts` | `table_id` | change alerts, newest first, with row, column and run references |
| `list_recipes` | none | the starter recipes as YAML text |
| `import_recipe` | `table_id`, `yaml_text` | the columns it added. No run starts |
| `export_recipe` | `table_id` | the table's recipe as YAML text |
| `preview_table_from_goal` | `goal` (plain English), optional `use_model` and `budget` (USD) | the proposed fields and columns and a `preview_id`. Nothing is created. Free unless `use_model` is true, which asks the workspace's AI model within the budget |
| `create_table_from_goal` | `goal`, `preview_id`, optional `name`, `domains` | `table_id`, `inserted` and the columns. No run starts |
| `preview_clay_import` | `csv_text` (a Clay CSV export), optional `name`, `key_field` | field names, row count, the key field and duplicate CSV lines. Nothing is written |
| `import_clay` | the same | the new `table_id` and the number of rows `inserted`. No run starts |
| `correct_answer` | `table_id`, `row_id`, `column_id`, `value` (the column's answer type), optional `reason` | the new answer with the original, author and reason. Refreshes keep it |
| `remove_correction` | `table_id`, `row_id`, `column_id` | the restored original answer |
| `column_accuracy` | `table_id` | per column: cells answered and cells corrected |
| `similar_judgments` | `table_id`, `row_id`, `column_id` (a reasoning column) | up to 20 similar companies (same industry and size band) with their judgment and whether a user corrected it |
| `publish_report` | `table_id`, `column_id` (a reasoning column), optional `expires_in_hours` (1 to 720, default 168), `domain_field` | a read-only client view of passing accounts (domain, reason, sources; no costs, prompts, providers or notes) and its `link`, shown once. Owners only |
| `list_reports` | `table_id` | report IDs and expiry times |
| `revoke_report` | `table_id`, `report_id` | nothing; the link stops working at once |
| `save_account_note` | `domain`, `text` | the saved note, shown on that company's rows in every table of the workspace |
| `read_account_note` | `domain` | the note |
| `remove_account_note` | `domain` | nothing; the note is removed from every table |
| `share_accounts` | `table_id`, `target_workspace_id`, `row_ids` (up to 500), `column_ids` (up to 30) | a pending share. Copies answers and sources only; the other workspace's owner must accept. Owners only |
| `list_account_shares` | none | shares offered and received, with grant, accept and withdraw times; no account data |
| `accept_account_share` | `share_id` | the accepted share. Owners of the receiving workspace only |
| `read_account_share` | `share_id` | the shared accounts, once accepted |
| `withdraw_account_share` | `share_id` | nothing; the shared data is erased at once and the record kept |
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
`pdl` (People Data Labs), `apollo`, `hunter`, or `input` (a value already in the
row). For company facts, set `waterfall` to try providers in order, such as
`["apollo", "hunter", "pdl", "web"]`: the first usable answer wins, and the cell
cost includes every attempt. Set `"checker": true` to have a second model
call check each answer against its quote; unsupported answers are flagged,
never hidden. Set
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
