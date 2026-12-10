"""users.tipo_professor: Professor Parceria | Professor Pro (Lote 15a)
Revision ID: e7b2f4a91c36
Revises: c4d81e6f2a90
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "e7b2f4a91c36"
down_revision = "c4d81e6f2a90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("tipo_professor", sa.String(length=20), nullable=True, server_default="PARCERIA"),
    )


def downgrade() -> None:
    op.drop_column("users", "tipo_professor")