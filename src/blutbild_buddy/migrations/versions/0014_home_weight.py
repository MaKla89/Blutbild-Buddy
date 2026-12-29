"""Home weight readings"""

import sqlalchemy as sa
from alembic import op

revision = '0014'
down_revision = '0013'


def upgrade() -> None:
    op.create_table('weight_files',
    sa.Column('id', sa.String(length=16), nullable=False),
    sa.Column('person_id', sa.String(length=16), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('created_by', sa.String(length=60), nullable=False),
    sa.ForeignKeyConstraint(['person_id'], ['people.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('weight_files', schema=None) as batch_op:
        batch_op.create_index('ix_weight_files_person_id', ['person_id'], unique=False)

    op.create_table('weight_readings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('person_id', sa.String(length=16), nullable=False),
    sa.Column('file_id', sa.String(length=16), nullable=True),
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('time', sa.String(length=5), nullable=True),
    sa.Column('value', sa.Double(), nullable=False),
    sa.Column('unit', sa.String(length=40), nullable=False),
    sa.Column('note', sa.String(length=200), nullable=False),
    sa.Column('removed', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.CheckConstraint('value > 0', name='ck_weight_readings_value'),
    sa.ForeignKeyConstraint(['file_id'], ['weight_files.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['person_id'], ['people.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('weight_readings', schema=None) as batch_op:
        batch_op.create_index('ix_weight_readings_file_id', ['file_id'], unique=False)
        batch_op.create_index('ix_weight_readings_person_id', ['person_id', 'day'], unique=False)

    op.create_table('weight_sources',
    sa.Column('reading_id', sa.Integer(), nullable=False),
    sa.Column('file_id', sa.String(length=16), nullable=False),
    sa.ForeignKeyConstraint(['file_id'], ['weight_files.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['reading_id'], ['weight_readings.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('reading_id', 'file_id')
    )
    with op.batch_alter_table('weight_sources', schema=None) as batch_op:
        batch_op.create_index('ix_weight_sources_file_id', ['file_id'], unique=False)
