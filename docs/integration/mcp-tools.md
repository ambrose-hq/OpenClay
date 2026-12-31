# MCP tools

The same operations are available as MCP tools, CLI commands
(`python -m clients <name-with-dashes>`) and HTTP routes. Money values are
strings in US dollars. A budget of `"0"` means the run can't spend anything:
it can only use stored facts and formulas.

| Tool | Arguments | Returns |
|---|---|---|
| `create_table` | `name`, `row_key_field`, `key_type` (`domain` or `text`), `fields` | the new table's ID |
| `import_csv` | `csv_text`, `mapping` (CSV header to field), `row_key_field`, optional `table_id`, `name`, `key_type` | `table_id`, `inserted`, `duplicate_lines`, `invalid_rows` |
| `add_column` | `table_id`, `kind` (`research`, `reasoning`, [`ai`](ai-columns.md) or [`calculated`](calculated-columns.md)), `definition` | the column with its version |
| `ask_table` | `table_id`, `question`, optional `earlier`, `provider`, `model`, `budget` (default $0.05) | [Answer and query](ask.md), with cost and gaps |
| `read_table` | `table_id`, optional `filters` and `sort` or `view_id`, `limit`, `offset` | Columns and matching rows |
| `list_views` | `table_id`, optional `limit`, `offset` | [Saved filters and sort orders](table-views.md) |
| `save_view` | `table_id`, `name`, optional `filters`, `sort`, `view_id` to replace | Saved view and ID |
| `delete_view` | `table_id`, `view_id` | Removes only the view |
| `estimate_run` | `table_id` and optional selection below | Rows, cells, memory hits, unpriced cells, estimated cost and the highest it can reach |
| `run` | `table_id`, `budget`, `cell_budget` and the same selection | Run ID, status and spend |
| `import_crm` | `provider` (`hubspot` or `salesforce`), optional `name` to start or `table_id` to refresh | Table ID and totals across all batches |
| `list_column_groups` | optional `limit`, `offset` | Saved groups, columns and required input fields |
| `save_column_group` | `table_id`, `name`, `column_ids` | Selected definitions and their dependencies |
| `install_column_group` | `table_id`, `group_id`, optional `mapping` from source to destination fields | Newly installed columns |
| `delete_column_group` | `group_id` | Removes the saved group and keeps installed copies |
| `edit_row` | `table_id`, `row_id`, optional `inputs` and `tags` | Updated inputs and tags |
| `find_duplicates` | `table_id`, `field`, optional `match` (`text` or `domain`), `limit`, `offset` | Groups of row IDs |
| `preview_row_merge` | `table_id`, `field`, `row_ids`, `keep_id`, optional `match` | [Proposed changes](table-rows.md) and approval token |
| `merge_rows` | Same selection plus `approval` from the confirmed preview | Kept ID and number removed |
| `delete_rows` | `table_id`, selected `row_ids`, `confirm` set to true after user approval | Number removed |
| `update_column` | `table_id`, `column_id`, any of `name`, `hidden`, zero-based `position` | Updated column layout |
| `column_dependencies` | `table_id`, `column_id` | [References blocking removal](table-columns.md) |
| `delete_column` | `table_id`, `column_id`, `confirm` with the exact current name | Removes the column and its history |
| `status` | `run_id` | progress, spend, pause reason, [why answers failed](run-choices.md#why-answers-failed), and any cell conflicts |
| `simulate` | `table_id`, `name`, `criterion`, `budget`, optional `target_count` | a scenario with `summary` (before, after, kept, new, dropped, cost, `tipping_points` for each numeric threshold, and `options` to reach `target_count` when the result falls short) and per-row details |
| `compare` | `ids` (two or more scenario IDs) | the scenarios side by side |
| `apply` | `scenario_id`, optional `segment` | `rows` changed. With `segment`, the rule is saved for that segment's future runs |
| `export` | `table_id` | CSV text |
| `list_runs` | `table_id` | the table's runs, newest first, and whether each can be compared |
| `explain_change` | `table_id`, `before_run_id`, `after_run_id`, `column_id`, optional `metric` (`passed` or `filled`) | before and after counts, the rows that changed, and the smallest set of rule changes that explains them |
| `find_contacts` | `table_id`, `name`, `input_field` (the domain field), `role` (a job title), optional `providers` (`hunter`, `apollo`, in order; Hunter alone when left out), `limit` (1 to 5) | a column of named work contacts: name, title, work email, source and confidence. Start a `run` to fill it |
| `preview_company_search` | at least one of `industry`, `location`, `employees_min`, `employees_max`, `funding_min`, `funding_max`; optional `page`, `limit` (up to 100) | `max_cost`, `max_rows` and a `preview_id`. Nothing is spent |
| `build_company_list` | `search` (the same filters), `preview_id`, `budget`, optional `name` or a domain-keyed `table_id` to append | `table_id`, `inserted`, `skipped`, `cost` |
| `schedule_refresh` | `table_id`, `frequency` (`daily` or `weekly`), `budget`, optional `cell_budget`, `column_ids`, `alert_if` (such as `new > old`), `signals` | the schedule and its next run time (UTC) |
| `cancel_schedule` | `table_id` | nothing; past runs are kept |
| `list_alerts` | `table_id`, optional `signal`, `limit`, `offset` | change alerts, newest first, with row, column and run references |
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
| `save_account_note` | `domain`, `text` | the saved note, shown on that company's rows in every table of the workspace |
| `read_account_note` | `domain` | the note |
| `remove_account_note` | `domain` | nothing; the note is removed from every table |
| `read_account_share` | `share_id` | the shared accounts, once accepted |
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

Publishing a client report and sharing accounts with another workspace are not
tools. They send data outside the workspace, so an owner does them while signed in.

The CRM and Slack tools use the connection a workspace owner saved under
`PUT /v1/integrations/{hubspot|salesforce|slack}`. Any member can push, but
only owners can see or change a connection, and they only ever see it masked.

## Choosing rows and checking the price

Use the same `first`, `only` (`all`, `blank`, or `failed`), `row_ids`,
`column_ids`, `run_if`, `max_age_days` and `refresh_before` in the estimate
and run. A null estimate means some prices are unknown. Check the result and
set the spending limits before starting. The CLI takes JSON arrays and objects.

```sh
python -m clients read-table --table-id 7 --filters '[{"field":"city","op":"eq","value":"London"}]' --sort '[{"field":"domain","direction":"asc"}]'
python -m clients estimate-run --table-id 7 --first 5 --only blank --run-if '[{"field":"domain","op":"filled"}]'
```

To watch a company, check the column's `signals` in `read_table`. Pass a list
like `[{"column_id":12,"kind":"funding"}]` to `schedule_refresh`. Use one
kind per column. The other kinds are `news`, `hiring`, `question`, `job_change`,
`new_hire` and `promotion`. The last three require a contacts column with Apollo.
`question` watches a yes or no question to the web, and alerts when the answer
becomes yes. Any question you can write works, so add a column for it first.

Use an owner access key for `import_crm`. Member keys and delegated OAuth
tokens cannot import. Only a signed-in owner can manage the connection.
Imports read companies or accounts in batches of up to 5,000. If a later
batch fails, refresh the returned table ID to retry without duplicating rows.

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
A missing fact stays unknown, even under `not` or a comparison. For example,
`founded_after_2015 and based_in_sf` is false for a company founded in 1999
even when its location is unknown. If it was founded in 2022, the answer stays
blank until its location is known. With `or`, a single true input settles the
answer. Simulate includes only facts that can still affect the decision in
`missing`. A fact that was skipped, failed or not found is in `unanswered`, and
its row does not qualify.

## Errors

Every tool error carries the HTTP status and a short message:
- `401`: the access key is missing, unknown or revoked.
- `404`: not found in your workspace. Other workspaces' records are never revealed.
- `409`: a conflict, such as conflicting segment rules or a run already in progress.
- `422`: invalid input.
