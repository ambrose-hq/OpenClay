"""Allow encrypted Pipedrive and Attio connections."""

from alembic import op

revision = "0038"
down_revision = "0036"

CHECK = "integrations_provider_check"


def upgrade():
    op.drop_constraint(CHECK, "integrations", type_="check")
    op.create_check_constraint(
        CHECK,
        "integrations",
        "provider IN ('hubspot','salesforce','slack','pipedrive','attio')",
    )


def downgrade():
    # Require removal of new connections before downgrading, never discard keys.
    op.drop_constraint(CHECK, "integrations", type_="check")
    op.create_check_constraint(
        CHECK, "integrations", "provider IN ('hubspot','salesforce','slack')"
    )
