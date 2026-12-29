# Calculated columns

See [web questions](web-questions.md) for asking about several columns or for several
answers at once.

`GET /v1/tables/{id}/columns` lists the columns in order. Each `definition` can be
changed and sent back to the route that edits that kind of column. For a column that calls
another web service, only a signed-in owner sees the `definition`, because a web address
can hold a secret. Others get null, and only a signed-in owner can download such a table's
recipe.

Use `PATCH /v1/tables/{id}/columns/{column_id}` with any of `name`, `position`
(zero-based) and `hidden`. A successful response contains all three plus `id`.
Grid columns arrive in display order, including hidden columns with a
`hidden` flag. Hiding affects presentation only. CSV still includes them.

Renaming keeps the column ID and original research fact key. Rules referring
to the previous name get new versions, including segment overrides. The
server rewrites formula identifiers, leaving quoted strings intact. Free-text
prompts remain as written. Rename conflicts with parameter names and
required example fields return 409. Historical observations are unchanged.
A new name alone runs nothing again: answers made under the old name stay current.
Changing a column's question, model or parameters marks its old answers in the
row's `outdated` list until the next run.

Before deleting, read `GET /v1/tables/{id}/columns/{column_id}/dependencies`.
The result includes dependent `columns`, saved `views` and a `scheduled`
boolean for explicit schedule selections. Remove those references first.

`DELETE /v1/tables/{id}/columns/{column_id}?confirm={current_name}` returns
204. It removes the column, its results and evidence no other cell uses.
The operation leaves company memory, spend and other columns intact.
Published snapshots remain independent. Stop running work and resolve any
unconfirmed charges first. Stopped or paused runs affected by removal
cannot resume. Start a new run after editing.
