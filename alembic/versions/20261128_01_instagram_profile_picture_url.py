"""Store the Instagram avatar URL returned at OAuth discovery.

The accounts page shows the real Instagram avatar instead of the
Postenza brand mark; accounts connected before this change simply
show their initials until they reconnect.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261128_01"
down_revision = "20261127_02"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "instagram_accounts",
        sa.Column("profile_picture_url", sa.String(2048), nullable=True),
    )


def downgrade():
    op.drop_column("instagram_accounts", "profile_picture_url")
