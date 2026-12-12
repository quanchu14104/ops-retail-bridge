"""Paid fresh-product lines from the Retail-AI kiosk."""
from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "retail_sales",
        sa.Column("order_id", sa.String(36), primary_key=True),
        sa.Column("product_id", sa.Integer, sa.ForeignKey("products.id"), primary_key=True),
        sa.Column("order_code", sa.String(50), nullable=False),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("unit_price_vnd", sa.Integer, nullable=False),
        sa.Column("paid_at", sa.String(40), nullable=False),
    )
    op.create_index("ix_retail_sales_paid_at", "retail_sales", ["paid_at"])


def downgrade() -> None:
    op.drop_table("retail_sales")
