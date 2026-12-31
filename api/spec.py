"""Public operations use stable SDK names independent of handler or route aliases."""

from functools import lru_cache
from http import HTTPStatus

OPERATIONS = {
    "me": "Read the signed-in identity, current workspace, role and scopes.",
    "create_access_key": "Create an access key with an owner session. Save its token immediately.",
    "list_access_keys": "List masked access keys for the current owner session.",
    "revoke_access_key": "Revoke a workspace access key with an owner session.",
    "magic_link": "Request a single-use sign-in link by email from the app origin.",
    "invite": "Invite a member by email using an owner session.",
    "list_members": "List the workspace's members using an owner session.",
    "remove_member": "Remove a member and end their access at once using an owner session.",
    "list_invites": "List invitations that have not been used, using an owner session.",
    "cancel_invite": "Cancel a pending invitation by email using an owner session.",
    "invite_customer": "Invite a company to a workspace of its own, or send the email again. Only for the people who run the server.",
    "list_customers": "List invited companies and when they joined. Only for the people who run the server.",
    "cancel_customer": "Cancel an invitation that has not been used. Only for the people who run the server.",
    "request_invite": "Ask for an invitation from the website. No sign-in needed. Asking again replaces the earlier request.",
    "list_invite_requests": "List people who asked for an invitation. Only for the people who run the server.",
    "decline_invite_request": "Delete a request for an invitation without telling the person. Only for the people who run the server.",
    "confirm": "Exchange a single-use link for a browser session.",
    "logout": "Revoke the current session and expire the browser cookie.",
    "workspaces": "List all workspaces available to the signed-in user.",
    "switch_workspace": "Select a workspace membership and replace the session cookie.",
    "sign_in_options": "Read which optional ways to sign in are set up on this server. No sign-in needed.",
    "google": "Start Google sign-in and redirect the browser to the consent page.",
    "company": "Start sign-in with the provider of a verified company domain.",
    "company_callback": "Validate the company provider's redirect and start a session for that workspace only.",
    "read_company_login": "Read the company login settings, without the secret, and the DNS record that proves the domain.",
    "save_company_login": "Set the company's domain and OpenID Connect provider. Omit the secret to keep it for the same provider and client.",
    "verify_company_domain": "Look for the DNS record that proves the workspace controls the domain.",
    "require_company_login": "Choose whether members must use the company login. Owners can always sign in by email.",
    "remove_company_login": "Remove the company login. Members then sign in by email again.",
    "google_callback": "Validate the Google redirect and start a browser session.",
    "metadata": "Discover OAuth endpoints and supported grants for MCP clients.",
    "preflight": "Return cross-origin permissions for the OAuth endpoint.",
    "register": "Register an MCP OAuth client and its allowed redirect URIs.",
    "authorize": "Review access requested by an MCP client in a signed-in browser.",
    "approve": "Submit the signed-in user's consent decision.",
    "token": "Exchange a PKCE code or rotate an MCP refresh token.",
    "revoke": "Revoke the MCP grant associated with an access or refresh token.",
    "import_table": "Create a table from mapped CSV fields and report rejected lines.",
    "append_rows": "Import mapped CSV rows into a table, skipping existing row keys.",
    "export_csv": "Stream the current table and calculated values as CSV.",
    "create_table": "Create an empty table with a unique row key and input fields.",
    "list_tables": "List workspace tables in reverse creation order.",
    "delete_table": "Delete the table and its data after confirming the exact table name.",
    "read_grid": "Read table metadata, latest run and one page of rows with cell values.",
    "headers": "Parse a CSV header row before selecting an import mapping.",
    "history": "Read a cell's result versions, costs and supporting evidence, newest first.",
    "last_try": "Read how a cell's last finished try ended, with a reason code when it failed.",
    "research": "Create a research column using mapped inputs, web pages or company data.",
    "reasoning": "Create a formula or judgement column depending on existing columns.",
    "edit_column": "Save a new recipe version without changing the column name or kind.",
    "edit_row": "Edit input cells, including a unique row key, or replace segment tags.",
    "add_provider_key": "Encrypt a provider credential and return its masked suffix.",
    "list_provider_keys": "List configured providers and their masked credentials. A provider is not used for anything named in missing_prices until OPENCLAY_PRICES has those entries.",
    "delete_provider_key": "Delete a saved provider credential by ID.",
    "simulate": "Preview a criterion against a snapshot with stored-fact tipping points and optional target alternatives.",
    "compare": "Compare selected previews of the same criterion and table snapshot.",
    "read_scenario": "Read a saved scenario with its summary and row changes.",
    "refresh": "Recompute missing scenario facts within the supplied budget.",
    "apply": "Apply a preview to the table or to one segment.",
    "undo": "Restore the previous criterion and cell pointers if the table has not changed.",
    "start_run": "Queue a budgeted run for selected rows and columns and their prerequisites.",
    "run_status": "Inspect progress, spending, failures by reason, conflicts and unresolved provider charges.",
    "resolve": "Confirm a paused receipt as charged or not charged before resuming.",
    "control": "Stop or resume a run, optionally changing its budget on resume.",
    "connections": "List masked CRM and Slack destinations for the workspace owner.",
    "save_connection": "Set or rotate encrypted credentials and select Slack subscriptions.",
    "remove_connection": "Remove a destination and cancel its pending Slack deliveries.",
    "push_hubspot": "Send selected table fields to the connected HubSpot account.",
    "push_salesforce": "Send selected table fields to the connected Salesforce account.",
    "notify": "Post a filtered table summary to the workspace Slack destination.",
    "read_mailbox": "Read the connected mailbox, without its password, and any problem that paused sending.",
    "save_mailbox": "Connect or change the workspace mailbox. Omit the password to keep it for the same server and username.",
    "remove_mailbox": "Disconnect the mailbox and cancel its queued emails.",
    "list_mailboxes": "List every connected mailbox, without passwords, with any problem that paused it and when it was last read for replies.",
    "add_mailbox": "Connect another mailbox. New emails are shared between the connected ones.",
    "change_mailbox": "Change one mailbox. Omit the password to keep it for the same server and username.",
    "remove_one_mailbox": "Disconnect one mailbox and cancel the emails queued to go out from it.",
    "test_one_mailbox": "Send a test email from one mailbox to its own from address.",
    "list_campaigns": "List each batch of approved emails with how many people were sent it, replied, bounced and unsubscribed, for each version.",
    "test_mailbox": "Send a test email from the mailbox to its own from address.",
    "preview_emails": "Render each email for the selected rows and explain every skipped row. Nothing is sent.",
    "send_emails": "Queue exactly the previewed emails, using the approval value from the preview, in a browser session.",
    "list_emails": "List a table's emails in the current mode, newest first, optionally with one status.",
    "cancel_emails": "Cancel a table's queued emails, or only the given ones.",
    "mark_replied": "Cancel every queued email to a person who has replied.",
    "list_opt_outs": "List addresses this workspace must not email.",
    "add_opt_out": "Stop all emails from this workspace to an address and cancel its queued ones.",
    "remove_opt_out": "Remove an address from the opt-out list.",
    "unsubscribe_page": "Show the public confirmation page from an email's unsubscribe link. Opening it changes nothing.",
    "confirm_unsubscribe": "Record an opt-out from the public link, including one-click requests from mail apps.",
    "health": "Check whether the HTTP service is available.",
}

NAMES = {
    "POST /v1/access-keys": "create_access_key",
    "GET /v1/access-keys": "list_access_keys",
    "DELETE /v1/access-keys/{key_id}": "revoke_access_key",
    "POST /v1/workspaces/switch": "switch_workspace",
    "GET /v1/auth/google/callback": "google_callback",
    "POST /v1/tables/import": "import_table",
    "POST /v1/tables": "create_table",
    "GET /v1/tables": "list_tables",
    "PUT /v1/tables/{table_id}/columns/{column_id}": "edit_column",
    "PATCH /v1/tables/{table_id}/rows/{row_id}": "edit_row",
    "POST /v1/keys": "add_provider_key",
    "GET /v1/keys": "list_provider_keys",
    "DELETE /v1/keys/{key_id}": "delete_provider_key",
    "GET /v1/scenarios/{sid}": "read_scenario",
    "POST /v1/tables/{table_id}/runs": "start_run",
    "GET /v1/runs/{run_id}": "run_status",
    "PUT /v1/integrations/{provider}": "save_connection",
    "DELETE /v1/integrations/{provider}": "remove_connection",
}


def publish(app):
    generate = app.openapi

    @lru_cache(maxsize=1)
    def schema():
        result = generate()
        result["components"]["schemas"]["ApiError"] = {
            "type": "object",
            "properties": {"code": {"type": "string"}, "message": {"type": "string"}},
            "required": ["code", "message"],
        }
        for path, ops in result["paths"].items():
            for verb, op in ops.items():
                versioned = path.startswith("/v1/")
                original = op["operationId"]
                name = NAMES.get(
                    verb.upper() + " " + path,
                    original.split("_v1_")[0] if versioned else original.split("_")[0],
                )
                if name in OPERATIONS:
                    op["description"] = OPERATIONS[name]
                if verb != "options":
                    op["operationId"] = name
                    op["summary"] = name.replace("_", " ").capitalize()
                if not versioned:
                    continue
                if verb in {"post", "put", "delete", "patch"} and op.get("security"):
                    op.setdefault("parameters", []).append(
                        {
                            "in": "header",
                            "name": "Idempotency-Key",
                            "description": "Optional for access keys. Retry an identical write within 24 hours.",
                            "schema": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 160,
                            },
                        }
                    )
                if any(p["name"] == "offset" for p in op.get("parameters", [])):
                    op["responses"]["200"]["headers"] = {
                        "X-Next-Offset": {
                            "description": "Omitted on the last page. Supply this as the next offset.",
                            "schema": {"type": "integer"},
                        }
                    }
                for status in (401, 403, 404, 409, 422, 429, 503):
                    op["responses"][str(status)] = {
                        "description": HTTPStatus(status).phrase,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/ApiError"}
                            }
                        },
                    }
                if name in ("export_csv", "sheet_csv", "client_usage"):
                    content = op["responses"]["200"]["content"]
                    if name != "client_usage":
                        content.clear()
                    content["text/csv"] = {"schema": {"type": "string"}}
        return result

    app.openapi = schema
