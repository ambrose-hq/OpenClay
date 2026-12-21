"""Shared operations. The caller controls the local server URL, never the model."""

import os
import re
from urllib.parse import quote

import httpx


def api_url():
    return os.getenv("OPENCLAY_URL", "http://127.0.0.1:8000")


def token_source():
    """The caller's access key. The HTTP MCP server replaces this per request."""
    return os.getenv("OPENCLAY_TOKEN")


def request(method, path, body=None):
    # Every route is served under the versioned /v1 prefix.
    if not path.startswith("/v1/"):
        path = "/v1" + path
    token = token_source()
    headers = {"Authorization": "Bearer " + token} if token else {}
    with httpx.Client(base_url=api_url(), timeout=300, headers=headers) as client:
        response = client.request(method, path, json=body)
        if not response.is_success:
            raise ValueError(f"HTTP {response.status_code}: {response.text[:500]}")
        if response.status_code == 204:
            return {}
        if path.endswith(("/export", "/recipe")) and method == "GET":
            return response.text
        return response.json()


def create_table(
    name: str,
    row_key_field: str,
    key_type: str = "text",
    fields: list[str] | None = None,
):
    """Create an empty table with a domain or text key."""
    return request(
        "POST",
        "/tables",
        {
            "fields": fields or [],
            "name": name,
            "row_key_field": row_key_field,
            "key_type": key_type,
        },
    )


def import_csv(
    csv_text: str,
    mapping: dict[str, str],
    row_key_field: str,
    table_id: int | None = None,
    name: str = "Companies",
    key_type: str | None = None,
):
    """Map CSV headers to fields and import rows into a new or existing table."""
    path = f"/tables/{table_id}/import" if table_id is not None else "/tables/import"
    return request(
        "POST",
        path,
        {
            "csv_text": csv_text,
            "mapping": mapping,
            "row_key_field": row_key_field,
            "name": name,
            "key_type": key_type,
        },
    )


def add_column(table_id: int, kind: str, definition: dict):
    """Add research (name, prompt, input_field, source, or an ordered waterfall such as ["apollo","hunter","pdl","web"]) or reasoning (name, formula or prompt and depends_on; a prompt judgment that depends on industry and employees may set use_examples to show the model a few corrected answers from similar companies)."""
    if kind not in ("research", "reasoning"):
        raise ValueError("Choose research or reasoning")
    return request("POST", f"/tables/{table_id}/{kind}", definition)


def run(table_id: int, budget: str = "0", cell_budget: str = "0"):
    """Queue a run with explicit total and per-cell dollar limits."""
    return request(
        "POST",
        f"/tables/{table_id}/runs",
        {"budget": budget, "cell_budget": cell_budget},
    )


def status(run_id: int):
    """Check progress, spend and any pause reason."""
    return request("GET", f"/runs/{run_id}")


def simulate(table_id: int, name: str, criterion: dict, budget: str = "0", target_count: int | None = None):
    """Preview a new reasoning definition without changing live cells. The summary has tipping_points: for each numeric threshold, the range it can move without changing who qualifies. With target_count, a result that falls short also lists options: a threshold change that reaches it (at $0, from stored facts), researching the missing rows at their price, or accepting the result."""
    body = {"name": name, "criterion": criterion, "budget": budget}
    if target_count is not None:
        body["target_count"] = target_count
    return request("POST", f"/tables/{table_id}/simulate", body)


def compare(ids: list[int]):
    """Compare at least two scenario IDs."""
    return request(
        "GET", "/scenarios/compare?" + "&".join(f"ids={int(i)}" for i in ids)
    )


def apply(scenario_id: int, segment: str | None = None):
    """Apply a confirmed preview to a segment or the entire table."""
    return request("POST", f"/scenarios/{scenario_id}/apply", {"segment": segment})


def export(table_id: int):
    """Return the current table as CSV text."""
    return request("GET", f"/tables/{table_id}/export")


def push_hubspot(
    table_id: int,
    mapping: dict[str, str],
    domain_field: str = "domain",
    only: str | None = None,
    create_properties: bool = False,
):
    """Upsert the table's companies into the workspace's HubSpot by domain. mapping: column name to HubSpot property."""
    return request(
        "POST",
        f"/tables/{table_id}/push/hubspot",
        {
            "mapping": mapping,
            "domain_field": domain_field,
            "only": only,
            "create_properties": create_properties,
        },
    )


def push_salesforce(
    table_id: int,
    mapping: dict[str, str],
    domain_field: str = "domain",
    only: str | None = None,
):
    """Upsert the table's companies into the workspace's Salesforce Accounts by website. mapping: column name to Account field."""
    return request(
        "POST",
        f"/tables/{table_id}/push/salesforce",
        {"mapping": mapping, "domain_field": domain_field, "only": only},
    )


def notify_slack(table_id: int, only: str | None = None, show: list[str] | None = None):
    """Post a summary of the table to the workspace's Slack channel. only: a yes/no column to filter rows."""
    return request(
        "POST",
        f"/tables/{table_id}/notify/slack",
        {"only": only, "show": show or []},
    )


def create_client(name: str, monthly_cap: str):
    """Create a client workspace with a monthly dollar cap. Returns its first access key, shown once."""
    return request("POST", "/clients", {"name": name, "monthly_cap": monthly_cap})


def list_clients():
    """List your client workspaces with their monthly caps."""
    return request("GET", "/clients")


def set_client_cap(client_id: int, monthly_cap: str):
    """Change a client's monthly dollar cap. It applies to the next paid call."""
    return request("PATCH", f"/clients/{client_id}", {"monthly_cap": monthly_cap})


def client_usage(client_id: int, month: str | None = None):
    """Spend and open reservations by column and provider for a UTC month (YYYY-MM, default this month)."""
    if month is not None and not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
        raise ValueError("Use a month like 2027-01")
    query = f"?month={month}" if month else ""
    return request("GET", f"/clients/{client_id}/usage{query}")


def set_test_mode(enabled: bool):
    """Turn test mode on or off for this workspace. In test mode every provider is synthetic and free, and CRM and Slack pushes are simulated."""
    return request("PUT", "/settings", {"test_mode": enabled})


def add_webhook(url: str, events: list[str]):
    """Send signed events (run.finished, run.paused, alert.raised) to a public HTTPS URL. Returns the signing secret once."""
    return request("POST", "/webhooks", {"url": url, "events": events})


def list_webhooks():
    """List this workspace's webhooks, without their secrets."""
    return request("GET", "/webhooks")


def list_runs(table_id: int):
    """List a table's runs, newest first, with their columns and whether they can be compared."""
    return request("GET", f"/tables/{table_id}/runs")


def explain_change(
    table_id: int,
    before_run_id: int,
    after_run_id: int,
    column_id: int,
    metric: str = "passed",
):
    """Explain why a column's pass count (or, with metric "filled", fill count) changed between two completed runs. Returns the smallest set of rule changes that accounts for it. Makes no provider calls."""
    return request(
        "POST",
        f"/tables/{table_id}/blame",
        {
            "before_run_id": before_run_id,
            "after_run_id": after_run_id,
            "column_id": column_id,
            "metric": metric,
        },
    )


def find_contacts(
    table_id: int,
    name: str,
    input_field: str,
    role: str,
    providers: list[str] | None = None,
    limit: int = 1,
):
    """Add a column of named work contacts (name, title, work email, confidence) for a job title at each row's domain. Providers: "hunter" and/or "apollo", in order. Start a run to fill it."""
    body = {"name": name, "input_field": input_field, "role": role, "limit": limit}
    if providers is not None:
        body["providers"] = providers
    return request("POST", f"/tables/{table_id}/contacts", body)


def preview_company_search(
    industry: str | None = None,
    location: str | None = None,
    employees_min: int | None = None,
    employees_max: int | None = None,
    funding_min: int | None = None,
    funding_max: int | None = None,
    page: int = 1,
    limit: int = 25,
):
    """Estimate the most one page of a company search can cost, without searching. Returns preview_id for build_company_list."""
    search = {
        "industry": industry,
        "location": location,
        "employees_min": employees_min,
        "employees_max": employees_max,
        "funding_min": funding_min,
        "funding_max": funding_max,
        "page": page,
        "limit": limit,
    }
    return request(
        "POST",
        "/company-search/preview",
        {k: v for k, v in search.items() if v is not None},
    )


def build_company_list(
    search: dict,
    preview_id: str,
    budget: str,
    name: str | None = None,
    table_id: int | None = None,
):
    """Run one previewed company search page and add its companies to a new table, or to a domain-keyed table_id. search must match the preview's filters."""
    body = {"search": search, "preview_id": preview_id, "budget": budget}
    if name is not None:
        body["name"] = name
    if table_id is not None:
        body["table_id"] = table_id
    return request("POST", "/company-search", body)


def schedule_refresh(
    table_id: int,
    frequency: str,
    budget: str,
    cell_budget: str = "0",
    column_ids: list[int] | None = None,
    alert_if: str | None = None,
):
    """Re-research a table's out-of-date rows daily or weekly within a per-run budget. alert_if uses old and new, such as "new > old"; omit it to alert on any change."""
    body = {
        "frequency": frequency,
        "budget": budget,
        "cell_budget": cell_budget,
        "column_ids": column_ids or [],
    }
    if alert_if is not None:
        body["alert_if"] = alert_if
    return request("PUT", f"/tables/{table_id}/schedule", body)


def cancel_schedule(table_id: int):
    """Stop a table's scheduled refreshes. Past runs are kept."""
    return request("DELETE", f"/tables/{table_id}/schedule")


def list_alerts(table_id: int):
    """Change alerts for a table, newest first, with the row, column and run each refers to."""
    return request("GET", f"/tables/{table_id}/alerts")


def list_recipes():
    """The starter recipes, each as YAML text, for tables with a domain field."""
    return request("GET", "/recipes")


def import_recipe(table_id: int, yaml_text: str):
    """Add a recipe's columns to a table. Checks the whole file first and starts no run."""
    return request("POST", f"/tables/{table_id}/recipe", {"yaml_text": yaml_text})


def export_recipe(table_id: int):
    """A table's column definitions as recipe YAML, without rows or credentials."""
    return request("GET", f"/tables/{table_id}/recipe")


def preview_table_from_goal(goal: str, use_model: bool = False, budget: str = "0"):
    """Propose columns for a plain-English goal, such as "software companies with 50 to 200 employees hiring engineers and the head of sales". Creates nothing. Returns preview_id for create_table_from_goal. By default it is free and uses keyword rules; use_model=True asks the workspace's AI model instead, charged within budget (USD), and falls back to the rules if the model's answer is invalid."""
    body = {"goal": goal}
    if use_model:
        body |= {"use_model": True, "budget": budget}
    return request("POST", "/builder/preview", body)


def create_table_from_goal(
    goal: str,
    preview_id: str,
    name: str = "Prospects",
    domains: list[str] | None = None,
):
    """Create the previewed table with its columns and optional company domains. Starts no run; use run to fill it."""
    return request(
        "POST",
        "/builder",
        {"goal": goal, "preview_id": preview_id, "name": name, "domains": domains or []},
    )


def preview_clay_import(csv_text: str, name: str = "Clay export", key_field: str | None = None):
    """Check a Clay CSV export and show its field names, row count and duplicate lines. Writes nothing."""
    body = {"csv_text": csv_text, "name": name}
    if key_field is not None:
        body["key_field"] = key_field
    return request("POST", "/import/clay/preview", body)


def import_clay(csv_text: str, name: str = "Clay export", key_field: str | None = None):
    """Create a table from a Clay CSV export, keeping its values as text. key_field (a field name from the preview) removes duplicates; without it every row is kept. Starts no run."""
    body = {"csv_text": csv_text, "name": name}
    if key_field is not None:
        body["key_field"] = key_field
    return request("POST", "/import/clay", body)


def correct_answer(table_id: int, row_id: int, column_id: int, value: bool | int | float | str, reason: str | None = None):
    """Replace one cell's answer with a value the user knows is right, with an optional reason. It must match the column's answer type. Runs, scheduled refreshes and simulate keep it until remove_correction."""
    body = {"value": value}
    if reason is not None:
        body["reason"] = reason
    return request("PUT", f"/tables/{table_id}/cells/{row_id}/{column_id}/correction", body)


def remove_correction(table_id: int, row_id: int, column_id: int):
    """Undo a correction: restore the original answer and let refreshes update the cell again."""
    return request("DELETE", f"/tables/{table_id}/cells/{row_id}/{column_id}/correction")


def column_accuracy(table_id: int):
    """For each column: how many cells have an answer and how many of those users corrected."""
    return request("GET", f"/tables/{table_id}/accuracy")


def similar_judgments(table_id: int, row_id: int, column_id: int):
    """How up to 20 similar companies in this workspace (same industry and size band) were judged in a reasoning column, and which of those answers users corrected."""
    return request("GET", f"/tables/{table_id}/cells/{row_id}/{column_id}/similar")


def publish_report(table_id: int, column_id: int, expires_in_hours: int = 168, domain_field: str | None = None):
    """Publish a read-only client view of the accounts that pass a reasoning column: each account's domain, a short reason and its sources. Costs, prompts, provider names and notes are never included. Returns a link path (append it to the app address) that expires after expires_in_hours (1 to 720). Owners only. The link is shown once, so give it to the user."""
    body = {"column_id": column_id, "expires_in_hours": expires_in_hours}
    if domain_field is not None:
        body["domain_field"] = domain_field
    return request("POST", f"/tables/{table_id}/reports", body)


def list_reports(table_id: int):
    """List a table's published client views with their IDs and expiry times. Links are not shown again."""
    return request("GET", f"/tables/{table_id}/reports")


def revoke_report(table_id: int, report_id: int):
    """Revoke a client view's link at once and delete its snapshot."""
    return request("DELETE", f"/tables/{table_id}/reports/{report_id}")


def save_account_note(domain: str, text: str):
    """Save or replace a note about a company, keyed by its domain. It shows on that company's rows in every table of the workspace. Only call this when the user asks to save a note."""
    return request("PUT", f"/account-notes/{quote(domain, safe='')}", {"text": text})


def read_account_note(domain: str):
    """Read the saved note for a company domain in this workspace."""
    return request("GET", f"/account-notes/{quote(domain, safe='')}")


def remove_account_note(domain: str):
    """Delete a company's note from every table in the workspace."""
    return request("DELETE", f"/account-notes/{quote(domain, safe='')}")


def share_accounts(table_id: int, target_workspace_id: int, row_ids: list[int], column_ids: list[int]):
    """Offer a read-only copy of selected accounts (up to 500 rows and 30 columns) to another workspace. Only the answers and their sources are copied: never keys, costs, prompts or notes. Contact columns include people's names and work emails, so confirm with the user before including one. Owners only; the other workspace's owner must accept."""
    body = {"table_id": table_id, "target_workspace_id": target_workspace_id, "row_ids": row_ids, "column_ids": column_ids}
    return request("POST", "/account-shares", body)


def list_account_shares():
    """List shares this workspace has offered or received, with their consent and revocation times. No account data."""
    return request("GET", "/account-shares")


def accept_account_share(share_id: int):
    """Accept a share offered to this workspace. Owners only."""
    return request("POST", f"/account-shares/{share_id}/accept")


def read_account_share(share_id: int):
    """Read the accounts in an accepted share offered to this workspace."""
    return request("GET", f"/account-shares/{share_id}")


def withdraw_account_share(share_id: int):
    """Withdraw a share, from either side. The shared data is erased at once; the record of who granted, accepted and withdrew it is kept."""
    return request("DELETE", f"/account-shares/{share_id}")


operations = [
    create_table,
    import_csv,
    add_column,
    run,
    status,
    simulate,
    compare,
    apply,
    export,
    push_hubspot,
    push_salesforce,
    notify_slack,
    create_client,
    list_clients,
    set_client_cap,
    client_usage,
    set_test_mode,
    add_webhook,
    list_webhooks,
    list_runs,
    explain_change,
    find_contacts,
    preview_company_search,
    build_company_list,
    schedule_refresh,
    cancel_schedule,
    list_alerts,
    list_recipes,
    import_recipe,
    export_recipe,
    preview_table_from_goal,
    create_table_from_goal,
    preview_clay_import,
    import_clay,
    correct_answer,
    remove_correction,
    column_accuracy,
    similar_judgments,
    publish_report,
    list_reports,
    revoke_report,
    save_account_note,
    read_account_note,
    remove_account_note,
    share_accounts,
    list_account_shares,
    accept_account_share,
    read_account_share,
    withdraw_account_share,
]
