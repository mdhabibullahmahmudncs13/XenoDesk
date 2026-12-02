"""Add AiUsageEvent.outcome, supplier_quote_drafts, and supplier_quotes."""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261202_future_impl_tables"
down_revision: str | None = "20261202_widen_cart_listing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_TENANT_TABLES = (
    "supplier_quote_drafts",
    "supplier_quotes",
)


def upgrade() -> None:
    op.execute(
        "ALTER TABLE ai_usage_events ADD COLUMN IF NOT EXISTS outcome VARCHAR(32)"
    )

    op.create_table(
        "supplier_quote_drafts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("uploader_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("keyword", sa.String(255), nullable=True),
        sa.Column("image_path", sa.String(512), nullable=False),
        sa.Column("image_sha256", sa.String(64), nullable=False),
        sa.Column("mime_type", sa.String(32), nullable=False),
        sa.Column("ocr_lines", postgresql.JSONB(), nullable=False),
        sa.Column("extracted_items", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="staged"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_quote_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["uploader_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_supplier_quote_drafts_business_id",
        "supplier_quote_drafts",
        ["business_id"],
        if_not_exists=True,
    )

    op.create_table(
        "supplier_quotes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("confirmed_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("draft_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("keyword", sa.String(255), nullable=True),
        sa.Column("supplier_name", sa.String(255), nullable=True),
        sa.Column("source_reference", sa.String(255), nullable=True),
        sa.Column("items", postgresql.JSONB(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["confirmed_by_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("business_id", "draft_id", name="uq_supplier_quotes_business_draft"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_supplier_quotes_business_id",
        "supplier_quotes",
        ["business_id"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_supplier_quotes_keyword",
        "supplier_quotes",
        ["keyword"],
        if_not_exists=True,
    )

    for table in _NEW_TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (business_id::text = current_setting('app.business_id', true)) "
            f"WITH CHECK (business_id::text = current_setting('app.business_id', true))"
        )


def downgrade() -> None:
    for table in _NEW_TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

    op.drop_index("ix_supplier_quotes_keyword", table_name="supplier_quotes")
    op.drop_index("ix_supplier_quotes_business_id", table_name="supplier_quotes")
    op.drop_table("supplier_quotes")
    op.drop_index("ix_supplier_quote_drafts_business_id", table_name="supplier_quote_drafts")
    op.drop_table("supplier_quote_drafts")
    op.drop_column("ai_usage_events", "outcome")
