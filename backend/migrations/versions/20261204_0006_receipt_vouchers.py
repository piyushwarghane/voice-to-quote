"""receipt vouchers

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-04 05:53:40.059752

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('receipt_vouchers',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('contractor_id', sa.Integer(), nullable=False),
    sa.Column('quote_id', sa.Integer(), nullable=False),
    sa.Column('milestone_id', sa.Integer(), nullable=False),
    sa.Column('number', sa.String(length=16), nullable=False),
    sa.Column('amount', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('lines', sa.JSON(), nullable=False),
    sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('public_token', sa.String(length=32), nullable=False),
    sa.Column('pdf_key', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['contractor_id'], ['contractors.id'], name=op.f('fk_receipt_vouchers_contractor_id_contractors')),
    sa.ForeignKeyConstraint(['milestone_id'], ['milestones.id'], name=op.f('fk_receipt_vouchers_milestone_id_milestones')),
    sa.ForeignKeyConstraint(['quote_id'], ['quotes.id'], name=op.f('fk_receipt_vouchers_quote_id_quotes')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_receipt_vouchers')),
    sa.UniqueConstraint('contractor_id', 'number', name=op.f('uq_receipt_vouchers_contractor_id_number')),
    sa.UniqueConstraint('milestone_id', name=op.f('uq_receipt_vouchers_milestone_id')),
    sa.UniqueConstraint('public_token', name=op.f('uq_receipt_vouchers_public_token'))
    )
    with op.batch_alter_table('receipt_vouchers', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_receipt_vouchers_contractor_id'), ['contractor_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_receipt_vouchers_quote_id'), ['quote_id'], unique=False)



def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('receipt_vouchers', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_receipt_vouchers_quote_id'))
        batch_op.drop_index(batch_op.f('ix_receipt_vouchers_contractor_id'))

    op.drop_table('receipt_vouchers')
