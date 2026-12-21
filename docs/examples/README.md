# Regional suppliers

Each JSON file pairs one request with the actual response from a single
test-mode walkthrough. IDs, dates and hashes belong to that run. Use the IDs
from your responses when trying it yourself. Authentication headers are omitted.

1. [Import two suppliers](import.json), then [list tables](tables.json).
2. [Read employee counts](research.json), [set a rule](reasoning.json) and [find contacts](contacts.json).
3. [Queue work](start-run.json), [check completion](run.json) and [read the grid](grid.json).
4. [Correct a count](correct.json), [inspect history](history.json) and [restore it](restore.json).
5. [Preview a broader list](simulate.json), [apply](apply.json) and [undo](undo.json).
6. [Schedule refreshes](schedule.json) or [save a private note](save-note.json).

To regenerate all 25 exchanges from the repository root, use a migrated
disposable test database and the project Python environment.

```sh
OPENCLAY_WRITE_EXAMPLES=1 python -m pytest -q tests/test_examples.py
```

The generator uses an isolated workspace, synthetic providers and a rolled-back
test transaction. Normal test runs execute the same story without writing files.
