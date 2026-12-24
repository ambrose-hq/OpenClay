# Calculated columns

A calculated column works out a number, a text, or yes or no from other columns.
It uses no AI and costs nothing to run. Use it for lead scores, size bands,
joined text and clean-up.

```sh
curl -X POST https://api.<domain>/v1/tables/12/calculated \
  -H "Authorization: Bearer $OPENCLAY_TOKEN" -H "Content-Type: application/json" \
  -d '{
    "name": "score",
    "formula": "IF({{employees}} > 100, 40, 0) + IF({{country}} == \"US\", 30, 0)",
    "value_type": "number"
  }'
```

`value_type` is `number` (default), `string` or `bool`. `PUT
/v1/tables/{id}/calculated/{column_id}` replaces the formula.

## What a formula can use

| Part | Example |
|---|---|
| A field or another column | `{{employees}}`, `{{Head count}}` |
| Numbers | `+ - * /`, `ROUND(x, 2)`, `MIN(a, b)`, `MAX(a, b)`, `SUM(a, b)` |
| Comparing | `== != < <= > >=`, `{{country}} in ["US", "UK"]`, `and`, `or`, `not` |
| Choosing | `IF(test, then, otherwise)` |
| Blanks | `FIRST(a, b)` gives the first value that is not blank, `ISBLANK(a)` or `a == ""` |
| Joining text | `"Hi " & {{name}}`, `"Hi {{name}}"`, `JOIN(a, " ", b)` |
| Changing text | `LOWER(a)`, `UPPER(a)`, `REPLACE(a, "Inc", "")`, `SPLIT(a, "@", 2)`, where `-1` is the last part |
| Checking text | `CONTAINS(a, "bank", "finance")` is yes if any is found, `LEN(a)` |

- Text such as `$2,500` or `12%` counts as the number 2500 or 12.
- Comparing text ignores capitals.
- If a value the formula needs is blank, the answer is blank. A score never
  treats a missing fact as zero unless you say so: `FIRST({{employees}}, 0)`.
- Dividing by zero, or doing maths with words, leaves the row blank.
- Each answer keeps the sources of the facts it was worked out from.

## Try it, or have it written

`POST /v1/tables/{id}/calculated/try` takes `formula`, `value_type` and up to
five `row_ids`. It returns the answers and saves nothing.

`POST /v1/tables/{id}/calculated/suggest` takes a plain `request`, such as "40
points above 100 staff, 30 more in the US". A model writes the formula, which is
checked before you get it. Pass up to three `row_ids` to show the model sample
values. This is the only part that costs money: `budget` is 0.05 dollars unless
you choose another.
