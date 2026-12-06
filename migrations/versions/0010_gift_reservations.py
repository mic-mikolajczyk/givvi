"""Add global active gift reservations."""

from alembic import op
import sqlalchemy

revision = "0010_gift_reservations"
down_revision = "0009_event_linked_outbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gift_reservations",
        sqlalchemy.Column("gift_id", sqlalchemy.String(36), primary_key=True),
        sqlalchemy.Column("reserver_id", sqlalchemy.String(36), nullable=False),
        sqlalchemy.ForeignKeyConstraint(["gift_id"], ["gifts.id"], ondelete="CASCADE"),
        sqlalchemy.ForeignKeyConstraint(["reserver_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_gift_reservations_reserver_id", "gift_reservations", ["reserver_id"])


def downgrade() -> None:
    op.drop_index("ix_gift_reservations_reserver_id", table_name="gift_reservations")
    op.drop_table("gift_reservations")
