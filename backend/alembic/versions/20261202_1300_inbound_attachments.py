"""Add attachments JSONB column to inbound_message_events."""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261202_inbound_attachments"
down_revision: str | None = "20261202_future_impl_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE inbound_message_events "
        "ADD COLUMN IF NOT EXISTS attachments JSONB NOT NULL DEFAULT '[]'::jsonb"
    )


def downgrade() -> None:
    op.drop_column("inbound_message_events", "attachments")
    _ = sa
    _ = postgresql
