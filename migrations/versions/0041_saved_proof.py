"""Bring proof and shares saved by earlier versions up to what is saved now."""

from urllib.parse import urlsplit

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0041"
down_revision = "0040"

FIELDS = {"domain", "company domain", "website", "company website", "url"}


def shorten(address):
    """Keep only the website of an address, as new proof does."""
    return f"regexp_replace({address}, '^https?://([^/?#]*@)?([^/?#:]*).*$', 'https://\\2')"


def host(value):
    value = str(value or "").strip()
    try:
        name = urlsplit(value if "://" in value else "//" + value).hostname or ""
        name = name.encode("idna").decode().lower()
    except ValueError:
        return None
    return name.removeprefix("www.").removesuffix(".") or None


def companies(table, inputs):
    if table.key_type == "domain":
        return {inputs.get(table.row_key_field)}
    return {host(v) for k, v in inputs.items() if k.strip().lower() in FIELDS}


def upgrade():
    # Answers from web services, and test answers, which are not told apart by source.
    op.execute("ALTER TABLE evidence DISABLE TRIGGER immutable")
    op.execute(
        f"UPDATE evidence SET source_url = {shorten('source_url')} "
        "WHERE provider IN ('http', 'test') AND source_url ~ '^https?://'"
    )
    op.execute("ALTER TABLE evidence ENABLE TRIGGER immutable")
    op.execute(f"""
        UPDATE version_parts SET payload = jsonb_set(payload, '{{proof}}', (
            SELECT jsonb_agg(
                CASE WHEN p->>'provider' IN ('http', 'test')
                    THEN jsonb_set(p, '{{source_url}}', to_jsonb({shorten("p->>'source_url'")}))
                    ELSE p END ORDER BY n)
            FROM jsonb_array_elements(payload->'proof') WITH ORDINALITY AS item(p, n)))
        WHERE payload @> '{{"proof": [{{"provider": "http"}}]}}'
            OR payload @> '{{"proof": [{{"provider": "test"}}]}}'
    """)
    op.execute(f"""
        UPDATE events SET signal_source = jsonb_set(
            signal_source, '{{url}}', to_jsonb({shorten("signal_source->>'url'")}))
        WHERE signal_source->>'provider' IN ('http', 'test') AND signal_source ? 'url'
    """)
    name_shared_rows()


def name_shared_rows():
    """Shared companies without their row could not leave when the row was deleted for good.

    Find the row by company. When there is none, or more than one, withdraw the company.
    """
    db = op.get_bind()
    shares = db.execute(
        sa.text("""
        SELECT s.id, s.accounts, s.table_id, t.key_type, t.row_key_field
        FROM account_shares s LEFT JOIN tables t ON t.id = s.table_id
        WHERE EXISTS (
            SELECT FROM jsonb_array_elements(s.accounts) a WHERE NOT a ? 'row_id')
        """)
    ).all()
    for share in shares:
        rows = {}
        saved = db.execute(
            sa.text("""
            SELECT id, inputs FROM rows WHERE table_id = :table
            UNION ALL
            SELECT (r->>'id')::int, r->'inputs' FROM table_versions v
            JOIN version_parts p ON p.version_id = v.id
            CROSS JOIN jsonb_array_elements(p.payload->'rows') r
            WHERE v.table_id = :table
            """),
            {"table": share.table_id},
        )
        for row_id, inputs in saved:
            for company in companies(share, inputs):
                rows.setdefault(company, set()).add(row_id)
        accounts = []
        for account in share.accounts:
            found = rows.get(account["domain"], ())
            if "row_id" in account:
                accounts.append(account)
            elif len(found) == 1:
                accounts.append({"row_id": min(found), **account})
        db.execute(
            sa.text("UPDATE account_shares SET accounts = :accounts WHERE id = :id").bindparams(
                sa.bindparam("accounts", type_=JSONB)
            ),
            {"accounts": accounts, "id": share.id},
        )


def downgrade():
    # Earlier versions read the shorter addresses and the named rows just as well.
    pass
