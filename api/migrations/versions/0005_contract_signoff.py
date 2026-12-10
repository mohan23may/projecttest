"""contract sign-off: an organisation admin's signed acceptance of the tenant order's terms

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-10 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('platform_contract_signoffs',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('organisation_id', sa.String(), nullable=False),
    sa.Column('order_id', sa.String(), nullable=False),
    sa.Column('signed_by', sa.String(), nullable=False),
    sa.Column('signed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('terms_sha256', sa.String(), nullable=False),
    sa.Column('payload', sa.String(), nullable=False),
    sa.Column('signature', sa.String(), nullable=False),
    sa.Column('key_id', sa.String(), nullable=False),
    sa.ForeignKeyConstraint(['order_id'], ['platform_orders.id'], ),
    sa.ForeignKeyConstraint(['organisation_id'], ['organisations.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('organisation_id', 'order_id')
    )
    with op.batch_alter_table('platform_contract_signoffs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_platform_contract_signoffs_organisation_id'), ['organisation_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('platform_contract_signoffs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_platform_contract_signoffs_organisation_id'))
    op.drop_table('platform_contract_signoffs')
