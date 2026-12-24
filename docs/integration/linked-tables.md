# Rows between tables

POST `/v1/tables/{id}/send` to send a list of objects to another table.

```json
{"column_id":18,"item_fields":{"email":"email","name":"person"},"parent_fields":{"domain":"company"},"new_table_name":"People","row_key_field":"email"}
```

Map source fields to destination inputs. Use `$` for scalar items. Existing
destinations take `target_table_id` in place of the name and use their own
row key. The response gives `table_id`, `inserted`, `duplicates` and `invalid`.
The first item for a key wins. Copies survive deletion of the list.

POST `/v1/tables/{id}/lookups` on the receiving table to add a free column.

```json
{"name":"employer_size","local_field":"company","source_table_id":4,"match_field":"domain","mode":"first","value_field":"employees"}
```

Fields can be inputs or columns. Text keys are trimmed and lowercased.
Blank keys never match. First match uses ascending row ID and returns null
for no match. To count matches, set `mode` to `count` and omit `value_field`.
Run the column to update it. A change to the matching result or proof marks
the previous answer outdated. History includes `change.lookup.source_evidence_ids`
and row-local copies of the supporting evidence at zero cost. These links
stay in one workspace and cannot be exported in portable recipes.

GET `/v1/tables/{id}/columns/{column_id}/dependencies` lists each consuming
lookup under `lookups` with `table_id`, `table_name`, `column_id` and
`column_name`. Remove these lookups before deleting a match or value column.
A blocked deletion returns 409.
