"""platform content templates

Revision ID: 20261211_platform_content
Revises: 20261211_platform_reader_role
Create Date: 2026-12-11 12:00

Adds ``platform_content`` — the canonical FAQ answers and tour steps the
platform publishes to tenants.

**Why a template table.** The product's own content tables (``faq_entries``,
``tour_steps``) are tenant-scoped, which is right: a tenant edits its own
copy. But a change to the onboarding tour should reach every customer without
anyone editing thirty tenants by hand. The platform keeps the canonical version
here and pushes it down; the tenant's copy then behaves like any other tenant
content.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261211_platform_content"
down_revision: str | None = "20261211_platform_reader_role"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_content",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("content_key", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("body", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
        sa.Column("published_to", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["platform_admins.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kind", "content_key", name="uq_platform_content_kind_content_key"),
    )
    op.create_index(
        "ix_platform_content_kind_status", "platform_content", ["kind", "status"]
    )
    # The platform reader role holds SELECT on every table; give it the new one too.
    op.execute("GRANT SELECT ON TABLE platform_content TO xenovarients_platform")


def downgrade() -> None:
    op.execute("REVOKE ALL ON TABLE platform_content FROM xenovarients_platform")
    op.drop_index("ix_platform_content_kind_status", table_name="platform_content")
    op.drop_table("platform_content")
