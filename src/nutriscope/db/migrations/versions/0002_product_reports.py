"""signalements des utilisateurs (NSP-7)

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-03 17:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# Identifiants de la révision, utilisés par Alembic
revision: str = '0002'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('product_reports',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('product_code', sa.String(length=50), nullable=False),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('message', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("kind IN ('produit_manquant', 'incoherence')", name='chk_report_kind'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('idx_report_product_code', 'product_reports', ['product_code'], unique=False)


def downgrade() -> None:
    op.drop_index('idx_report_product_code', table_name='product_reports')
    op.drop_table('product_reports')
