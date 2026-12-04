"""part payments

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-04 06:39:55.316939

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('payments',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('contractor_id', sa.Integer(), nullable=False),
    sa.Column('quote_id', sa.Integer(), nullable=False),
    sa.Column('milestone_id', sa.Integer(), nullable=True),
    sa.Column('invoice_id', sa.Integer(), nullable=True),
    sa.Column('amount', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('upi_ref', sa.String(length=40), nullable=True),
    sa.Column('payer', sa.String(length=80), nullable=True),
    sa.Column('source', sa.String(length=12), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['contractor_id'], ['contractors.id'], name=op.f('fk_payments_contractor_id_contractors')),
    sa.ForeignKeyConstraint(['invoice_id'], ['quotes.id'], name=op.f('fk_payments_invoice_id_quotes')),
    sa.ForeignKeyConstraint(['milestone_id'], ['milestones.id'], name=op.f('fk_payments_milestone_id_milestones')),
    sa.ForeignKeyConstraint(['quote_id'], ['quotes.id'], name=op.f('fk_payments_quote_id_quotes')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_payments'))
    )
    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_payments_contractor_id'), ['contractor_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_payments_invoice_id'), ['invoice_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_payments_milestone_id'), ['milestone_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_payments_quote_id'), ['quote_id'], unique=False)

    with op.batch_alter_table('receipt_vouchers', schema=None) as batch_op:
        batch_op.add_column(sa.Column('payment_id', sa.Integer(), nullable=True))
        batch_op.drop_constraint(batch_op.f('uq_receipt_vouchers_milestone_id'), type_='unique')
        batch_op.create_index(batch_op.f('ix_receipt_vouchers_milestone_id'), ['milestone_id'], unique=False)
        batch_op.create_unique_constraint(batch_op.f('uq_receipt_vouchers_payment_id'), ['payment_id'])
        batch_op.create_foreign_key(batch_op.f('fk_receipt_vouchers_payment_id_payments'), 'payments', ['payment_id'], ['id'])



def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('receipt_vouchers', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_receipt_vouchers_payment_id_payments'), type_='foreignkey')
        batch_op.drop_constraint(batch_op.f('uq_receipt_vouchers_payment_id'), type_='unique')
        batch_op.drop_index(batch_op.f('ix_receipt_vouchers_milestone_id'))
        batch_op.create_unique_constraint(batch_op.f('uq_receipt_vouchers_milestone_id'), ['milestone_id'])
        batch_op.drop_column('payment_id')

    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_payments_quote_id'))
        batch_op.drop_index(batch_op.f('ix_payments_milestone_id'))
        batch_op.drop_index(batch_op.f('ix_payments_invoice_id'))
        batch_op.drop_index(batch_op.f('ix_payments_contractor_id'))

    op.drop_table('payments')
