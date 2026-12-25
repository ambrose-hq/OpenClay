# Researched company sample

Place the reviewed snapshot in `samples/researched-companies.json` before building the API image. The file contains one JSON object.

| Key | Contents |
| --- | --- |
| `name` | Table title |
| `researched_on` | Calendar date in YYYY-MM-DD format |
| `recipes` | Array of objects with `content_hash` and `spec` from RecipeVersion. Include every version referenced by a column, segment or answer. |
| `definition` | Output of `api.versions.definition(db, table)` |
| `batches` | Output of `list(api.versions.parts(db, table.id))` |

Export current answers from a completed live table with a formula criterion over the saved research columns. Keep the original identifiers and input hashes together. The loader remaps identifiers into the destination workspace. The fictional fixture in `tests/test_sample.py` exercises this format.

Before publishing, check each answer against its quote and public source. Confirm redistribution rights for each source. Exclude personal contact details, credentials and private workspace information, including in recipe prompts and row inputs.

The API returns 503 if the file is missing on first open. Existing samples retain their own data and research date until deleted.

## Sources

Every quote keeps the address of the page it came from. Quotes from Wikipedia are under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), not this project's licence. The others are short quotes from the companies' own websites. The companies are not connected with this project.
