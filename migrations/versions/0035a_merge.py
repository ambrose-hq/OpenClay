"""Merge 0035 with 0034a without rewriting previously applied migrations."""

revision = "0035a"
down_revision = ("0035", "0034a")


def upgrade():
    pass


def downgrade():
    pass
