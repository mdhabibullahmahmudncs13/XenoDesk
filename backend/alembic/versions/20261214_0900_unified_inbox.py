"""unified inbox

Revision ID: 20261214_unified_inbox
Revises: 20261211_platform_content
Create Date: 2026-12-14 09:00

Adds ``conversations`` and ``ai_message_drafts`` — the unified inbox's thread
index and its AI-drafted replies.

**Why a new table and not a widened ``customer_bubbles``.** A bubble needs a
customer; an inbox thread does not. A first-time buyer messaging for the first
time has no ``customers`` row and no qualifying order, so they have no bubble —
but they are still a conversation the shop must answer. ``conversations`` allows
``customer_id`` to be null and keys the thread on ``thread_key`` instead, which
resolves to ``customer:<id>`` once the identity is known.

``ai_message_drafts`` is separate from ``outbound_messages`` on purpose. A draft
sitting in ``outbound_messages.status = 'pending'`` would be picked up by
``claim_pending()`` and *sent* without anyone approving it. The AI drafts; a
human sends.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261214_unified_inbox"
down_revision: str | None = "20261211_platform_content"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_TENANT_TABLES = ("conversations", "ai_message_drafts")


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("thread_key", sa.String(length=255), nullable=False),
        sa.Column("channels", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("channel_user_ids", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column(
            "is_returning_customer", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("order_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_spend", sa.Numeric(12, 2), nullable=False, server_default="0.00"),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="BDT"),
        sa.Column("last_purchase_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_message_preview", sa.Text(), nullable=True),
        sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False, server_default="open"),
        sa.Column("link_customer_offered", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "business_id", "thread_key", name="uq_conversations_business_id_thread_key"
        ),
    )
    op.create_index(
        "ix_conversations_business_id_last_message_at",
        "conversations",
        ["business_id", "last_message_at"],
    )
    op.create_index(
        "ix_conversations_business_id_customer_id", "conversations", ["business_id", "customer_id"]
    )
    op.create_index("ix_conversations_business_id", "conversations", ["business_id"])

    op.create_table(
        "ai_message_drafts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("inbound_event_id", sa.Uuid(), nullable=True),
        sa.Column("reply", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("outcome", sa.String(length=32), nullable=True),
        sa.Column("grounded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("used_facts", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("approved_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("outbound_message_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["inbound_event_id"], ["inbound_message_events.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["outbound_message_id"], ["outbound_messages.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ai_message_drafts_business_id_conversation_id",
        "ai_message_drafts",
        ["business_id", "conversation_id"],
    )
    op.create_index(
        "ix_ai_message_drafts_business_id_status", "ai_message_drafts", ["business_id", "status"]
    )
    op.create_index("ix_ai_message_drafts_business_id", "ai_message_drafts", ["business_id"])

    # The reply path links a sent message back to its inbox thread.
    op.add_column("outbound_messages", sa.Column("conversation_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_outbound_messages_conversation_id_conversations",
        "outbound_messages",
        "conversations",
        ["conversation_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_outbound_messages_conversation_id", "outbound_messages", ["conversation_id"]
    )

    # An inbox reply to a sender whose identity was never resolved has no customer.
    op.alter_column("outbound_messages", "customer_id", existing_type=sa.Uuid(), nullable=True)

    for table in _NEW_TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (business_id::text = current_setting('app.business_id', true)) "
            f"WITH CHECK (business_id::text = current_setting('app.business_id', true))"
        )

    # The platform reader role holds SELECT on every table; give it the new ones too.
    op.execute("GRANT SELECT ON TABLE conversations TO xenovarients_platform")
    op.execute("GRANT SELECT ON TABLE ai_message_drafts TO xenovarients_platform")


def downgrade() -> None:
    for table in _NEW_TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

    op.execute("REVOKE ALL ON TABLE conversations FROM xenovarients_platform")
    op.execute("REVOKE ALL ON TABLE ai_message_drafts FROM xenovarients_platform")

    # customer_id becomes NOT NULL again — inbox replies to unresolved senders
    # cannot survive the downgrade, so they go first.
    op.execute("DELETE FROM outbound_messages WHERE customer_id IS NULL")
    op.alter_column("outbound_messages", "customer_id", existing_type=sa.Uuid(), nullable=False)

    op.drop_index("ix_outbound_messages_conversation_id", table_name="outbound_messages")
    op.drop_constraint(
        "fk_outbound_messages_conversation_id_conversations",
        "outbound_messages",
        type_="foreignkey",
    )
    op.drop_column("outbound_messages", "conversation_id")

    op.drop_index("ix_ai_message_drafts_business_id_status", table_name="ai_message_drafts")
    op.drop_index(
        "ix_ai_message_drafts_business_id_conversation_id", table_name="ai_message_drafts"
    )
    op.drop_index("ix_ai_message_drafts_business_id", table_name="ai_message_drafts")
    op.drop_table("ai_message_drafts")

    op.drop_index("ix_conversations_business_id_customer_id", table_name="conversations")
    op.drop_index("ix_conversations_business_id_last_message_at", table_name="conversations")
    op.drop_index("ix_conversations_business_id", table_name="conversations")
    op.drop_table("conversations")
