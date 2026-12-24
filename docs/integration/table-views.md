# Table views

Read `GET /v1/tables/{id}` with either a URL-encoded JSON `query` or a
`view_id`. The usual `limit`, `offset` and `X-Next-Offset` apply after
filtering and sorting. The ordinary grid is unchanged without these parameters.

The CSV endpoint `GET /v1/tables/{id}/export` accepts the same `query` or
`view_id`. It streams all matching rows in grid order, across every page.

```json
{
  "filters": [
    {"field": "domain", "op": "contains", "value": ".org"},
    {"column_id": 42, "op": "gte", "value": 50}
  ],
  "sort": [{"column_id": 42, "direction": "desc"}]
}
```

Use a mapped input `field` or a calculated `column_id` per rule. All filters
must match. Use up to 12 filters and four sort keys in priority order.
Ties use ascending row ID. Empty values sort last. Number results sort
numerically. For numeric strings in an input, set `"numeric": true` on the
sort key. Text comparisons ignore case. Numeric operands compare numbers.

- `eq`, `ne`, `contains`, `gt`, `gte`, `lt` and `lte` take a value.
  `ne` excludes blank cells. Use `blank` to find them separately.
- `in` takes a list of up to 50 values and matches any of them.
- `blank` and `filled` need no operand. Zero and false count as filled.
- `failed` selects a column whose last job failed unless the current cell
  was manually corrected. Pending work is excluded.
- `weak` matches a calculated result backed by flagged evidence, including
  a dependent formula. Use `proven` for a filled answer without flagged
  evidence, including a manual correction. Combine it with `eq` and
  `"value": true` for confirmed matches. All state filters need a column ID.

Save with `POST /v1/tables/{id}/views` using a unique `name` and the `query`
object. List definitions with GET at the same path. Use PUT with both fields
or DELETE at `/v1/tables/{id}/views/{view_id}`. A view belongs to one table
in one workspace. It reads live data and never copies or edits rows.
