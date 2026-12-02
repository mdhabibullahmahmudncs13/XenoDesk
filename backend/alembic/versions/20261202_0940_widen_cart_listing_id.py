"""Widen sourcing_cart_listings.listing_id and shipping_estimate for long marketplace URLs."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261202_widen_cart_listing"
down_revision: str | None = "20261119_market_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "sourcing_cart_listings",
        "listing_id",
        existing_type=sa.String(255),
        type_=sa.String(2048),
        existing_nullable=False,
    )
    op.alter_column(
        "sourcing_cart_listings",
        "shipping_estimate",
        existing_type=sa.String(255),
        type_=sa.String(512),
        existing_nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "sourcing_cart_listings",
        "shipping_estimate",
        existing_type=sa.String(512),
        type_=sa.String(255),
        existing_nullable=True,
    )
    op.alter_column(
        "sourcing_cart_listings",
        "listing_id",
        existing_type=sa.String(2048),
        type_=sa.String(255),
        existing_nullable=False,
    )
