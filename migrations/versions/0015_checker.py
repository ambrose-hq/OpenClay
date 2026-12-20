"""Store optional source checks alongside immutable evidence."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0015"
down_revision = "0014"


def upgrade():
    op.add_column("evidence", sa.Column("verification", JSONB))


def downgrade():
    op.drop_column("evidence", "verification")
