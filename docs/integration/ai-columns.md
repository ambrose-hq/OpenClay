# AI columns

An AI column writes one value per row from facts already in the table: a
sentence, a category, a score, a date, a list, or yes or no.

```sh
curl -X POST https://api.<domain>/v1/tables/12/ai \
  -H "Authorization: Bearer $OPENCLAY_TOKEN" -H "Content-Type: application/json" \
  -d '{
    "name": "opener",
    "instruction": "Write one friendly sentence to {{company}} about {{latest_news}}."
  }'
```

| Field | Meaning |
|---|---|
| `instruction` | What to write. `{{name}}` stands for an input field or another column. Use at least one. |
| `value_type` | `string` (default), `number`, `bool`, `date` or `list`. |
| `choices` | 2 to 50 texts. The answer is always one of them. |
| `lowest`, `highest` | Limits for a number, such as 0 and 100 for a score. |
| `provider`, `model` | Which model writes. Leave them out for the defaults. |

`PUT /v1/tables/{id}/ai/{column_id}` replaces the instruction.

## Try it first

`POST /v1/tables/{id}/ai/try` takes the same fields without `name`, plus up to
five `row_ids` and a `budget` (0.05 dollars unless you choose another). It
returns `answers` and the `cost`. Nothing is written to the table.

## What to expect

- The model sees only the values you name. It does not search the web. Use a
  research column to find a fact, then name that column here.
- A row stays blank, and costs nothing, when a value it needs is blank.
- A row also stays blank when the instruction needs a fact that is not in those
  values, such as a funding amount no column holds.
- An answer that breaks a rule is asked for once more, then left blank. The
  rules: one of the choices, within the limits, no gaps such as `[First name]`,
  and no number that is missing from the values and the instruction. To offer
  "15 minutes" in an email, write 15 in the instruction.
- Each answer keeps the sources of the facts it was written from.
- An answer is written again only when a fact or the instruction changes, or
  when you choose rows to run again. A schedule does not rewrite it.
- Formulas, emails and other columns can use the answer like any other.
