"""Post a table's results to a Slack channel through an incoming webhook.

    SLACK_WEBHOOK_URL=https://hooks.slack.com/services/... \
        python -m integrations.slack --table-id 1 --only fit --show employees

Only Slack's own webhook host is accepted, so a stored URL can never be used to
make requests anywhere else.
"""

import argparse
import json
import os
from urllib.parse import urlsplit

import httpx

from integrations.hubspot import left_out, weak

MAX_ROWS = 20
MAX_TEXT = 2900  # Slack refuses a section over 3,000 characters.


class SlackError(Exception):
    pass


def check_url(url):
    parts = urlsplit(url or "")
    if (
        parts.scheme != "https"
        or parts.hostname != "hooks.slack.com"
        or parts.port not in (None, 443)
        or parts.username
        or not parts.path.startswith("/services/")
    ):
        raise SlackError("Use a Slack incoming webhook URL (https://hooks.slack.com/services/...)")
    return url


def escape(text):
    """Stop text from web pages mentioning people or disguising a link."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def fmt(value):
    if value is None:
        return "–"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return f"{value:,}"
    return str(value)


def message(grid, only=None, show=(), key_field="domain"):
    """Build a short Slack message: how many rows pass, and the first few."""
    ids = {c["name"]: str(c["id"]) for c in grid["columns"]}
    unknown = ({only} - {None} | set(show)) - ids.keys()
    if unknown:
        raise SlackError("Unknown columns: " + ", ".join(sorted(unknown)))
    rows = [
        r for r in grid["rows"]
        if not only or (r["values"].get(ids[only]) is True and not weak(r, ids[only]))
    ]
    title = grid.get("name", "Table")
    summary = (
        f"*{title}*: {len(rows)} of {len(grid['rows'])} rows pass `{only}`"
        if only
        else f"*{title}*: {len(rows)} rows"
    )
    if held := left_out(grid, only):
        summary += f" ({held} more left out: weak proof)"
    summary = escape(summary)
    lines = []
    for row in rows[:MAX_ROWS]:
        key = row["inputs"].get(key_field) or f"row {row.get('id', '?')}"
        extra = ", ".join(
            f"{name} {'weak proof' if weak(row, ids[name]) else fmt(row['values'].get(ids[name]))}"
            for name in show
        )
        line = escape(f"• {key}" + (f": {extra}" if extra else ""))
        if sum(map(len, lines)) + len(lines) + len(line) > MAX_TEXT:
            break
        lines.append(line)
    if len(rows) > len(lines):
        lines.append(f"…and {len(rows) - len(lines)} more")
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": summary}}]
    if lines:
        blocks.append(
            {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}}
        )
    return {"text": summary.replace("*", ""), "blocks": blocks}


def post(url, payload, transport=None):
    with httpx.Client(timeout=10, transport=transport, follow_redirects=False) as client:
        response = client.post(check_url(url), json=payload)
    if response.status_code != 200:
        # Never include the webhook URL: it is the secret.
        raise SlackError(f"Slack {response.status_code}: {response.text[:200]}")


def main(argv=None):
    from clients import actions

    parser = argparse.ArgumentParser(prog="python -m integrations.slack")
    parser.add_argument("--table-id", type=int, required=True)
    parser.add_argument("--only", help="Count and list only rows where this column is true")
    parser.add_argument("--show", nargs="*", default=[], help="Columns to show per row")
    parser.add_argument("--key-field", default="domain")
    args = parser.parse_args(argv)
    try:
        url = check_url(os.getenv("SLACK_WEBHOOK_URL"))
        grid = actions.request("GET", f"/tables/{args.table_id}")
        post(url, message(grid, args.only, args.show, args.key_field))
    except (SlackError, httpx.HTTPError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps({"posted": True}))


if __name__ == "__main__":
    main()
