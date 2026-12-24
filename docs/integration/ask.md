# Ask your table

`POST /v1/tables/{id}/ask` answers a question in plain words.

```json
{"question": "How many UK companies have over 500 staff?", "budget": "0.05"}
```

A model turns the question into a query. The database then runs it over every
row, so a model never counts, adds up or states a total. Only a `read` answer,
such as a summary, is written by a model, from at most 40 matching rows.

- `plan` is how the question was read, with column names. Show it to people.
  `plan.answer` is `count`, `sum`, `average`, `min`, `max`, `list` or `read`.
- `missing` means no column holds the answer. `plan.message` is a question to
  research about each row and `plan.column` a name for the new column.
- `unclear` means the question could not be read. `plan.message` says why.
- `query` is the same query for `GET /v1/tables/{id}` and saved
  [views](table-views.md).
- `matched` of `total` rows fit. `value` holds a sum, average, lowest or
  highest, and `groups` the parts of a split, 50 at most.
- `rows` holds the first matching rows, 50 at most, or the rows a written
  answer rests on.
- `gaps` counts rows left out only because a column is empty or holds no number.
  `partial` lists columns with over 60 different values, where another spelling
  could be missed. `weak` counts rows with proof that the checker rejected.

To follow up, send up to six earlier questions with their plans, oldest first:

```json
{"question": "only the largest 5", "earlier": [{"question": "…", "plan": {}}]}
```

Choose a `provider` and `model`, or leave them out for the defaults. A reply
that cannot be used is asked for once more, within the same `budget`. `cost`
counts towards a client's monthly cap. Nothing in the table can change.
