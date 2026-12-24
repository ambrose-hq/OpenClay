# Web questions

A web question searches the web for each row and keeps the page and the exact
quote behind every answer.

```sh
curl -X POST https://api.<domain>/tables/12/research \
  -H "Authorization: Bearer $OPENCLAY_TOKEN" -H "Content-Type: application/json" \
  -d '{
    "name": "company_facts",
    "input_field": "domain",
    "prompt": "Leadership and history of the company",
    "checker": true,
    "answers": [
      {"name": "chief_executive", "prompt": "Who is the chief executive?"},
      {"name": "founded", "prompt": "In which year was it founded?", "value_type": "number"}
    ]
  }'
```

## Use other columns in the question

`{{name}}` in `prompt`, or in the `prompt` of an answer, stands for an input field
or another column: `"Who leads {{department}} in {{country}}?"`. `input_field`
still says which field holds the company.

- A row stays blank, and costs nothing, when a value the question needs is blank.
- Only the first 500 characters of a value are used.

## Ask several questions at once

`answers` holds 2 to 5 questions. Each has a `name`, a `prompt` and a
`value_type`: `string` (default), `number`, `bool`, `date` or `list`.

- Each answer gets its own column with that name. The question's own column lists
  everything that was found.
- Each answer needs its own quote. One without a quote stays blank, and the others
  are kept.
- When some answers are missing, it searches once more for those only, if the budget
  for the row allows.
- With `checker`, each proof is checked by its own model call.

To change the questions, send the whole definition to
`PUT /tables/{id}/columns/{column_id}`. A new answer gets a column. Delete an
answer's column before you leave that answer out.

Correct an answer in its own column, not in the list.

## Limits

- These answers are not reused in other tables. A question about one company, with
  one answer and no `{{name}}`, is.
- An alert for funding, hiring or news also needs a question of that simpler kind.
