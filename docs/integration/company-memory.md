# Workspace company memory

Research on a bare domain or homepage such as `https://www.acme.com/` can
be reused under `acme.com`. Paths, query strings and fragments are excluded,
including company profiles on a shared site. Contacts and copied input fields
are excluded. Memory starts empty because historical evidence does not
reliably identify every question parameter.

Read current answers and the workspace note with `GET /v1/companies/{domain}`.
Test and live observations stay separate. A signed-in workspace owner can
remove both sets with `DELETE /v1/companies/{domain}/memory`. This leaves
table history and notes intact.

A new correction after forgetting can create a new memory entry. We use the
original recipe version and check the row inputs, model, parameters and mode
against the stored input hash. When the inputs have changed, the original
parameters are unavailable or upstream dependencies prevent an exact match,
the correction stays on the cell. We never infer a new company from an edited
row. Withdrawing a correction removes its memory entry.
