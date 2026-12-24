"""Merge 0034 with 0033a without rewriting previously applied migrations."""

revision = "0034a"
down_revision = ("0034", "0033a")


def upgrade():
    pass


def downgrade():
    pass
