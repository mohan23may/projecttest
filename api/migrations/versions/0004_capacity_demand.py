"""capacity demand pipeline, read by the capacity forecast

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-09 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('capacity_demand',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('organisation_id', sa.String(), nullable=False),
    sa.Column('project_id', sa.String(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('kind', sa.String(), nullable=False),
    sa.Column('gpu_type', sa.String(), nullable=False),
    sa.Column('gpu_count', sa.Integer(), nullable=False),
    sa.Column('start_month', sa.String(), nullable=False),
    sa.Column('duration_months', sa.Integer(), nullable=True),
    sa.Column('every_months', sa.Integer(), nullable=True),
    sa.Column('stage', sa.String(), nullable=False),
    sa.Column('likelihood', sa.Float(), nullable=False),
    sa.Column('region', sa.String(), nullable=False),
    sa.Column('note', sa.String(), nullable=True),
    sa.Column('created_by', sa.String(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('decided_by', sa.String(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['organisation_id'], ['organisations.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('capacity_demand', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_capacity_demand_organisation_id'), ['organisation_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_capacity_demand_project_id'), ['project_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('capacity_demand', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_capacity_demand_project_id'))
        batch_op.drop_index(batch_op.f('ix_capacity_demand_organisation_id'))
    op.drop_table('capacity_demand')
