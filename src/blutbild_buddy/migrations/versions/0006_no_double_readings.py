"""Rules against double and impossible entries, and readings that stand in several files"""

import sqlalchemy as sa
from alembic import op

revision = '0006'
down_revision = '0005'


def upgrade() -> None:
    # None of these tables has others that depend on it, so they can be built anew.
    with op.batch_alter_table('entries', schema=None) as batch_op:
        batch_op.create_check_constraint('ck_entries_kind', "kind IN ('value', 'finding')")
        batch_op.create_check_constraint('ck_entries_decision', "decision IN ('use', 'skip')")
    with op.batch_alter_table('results', schema=None) as batch_op:
        batch_op.create_check_constraint('ck_results_kind', "kind IN ('number', 'words', 'titer', 'none')")
        batch_op.create_check_constraint('ck_results_value', "kind != 'number' OR value IS NOT NULL")
        batch_op.create_check_constraint('ck_results_sign', "sign IN ('<', '>')")
        batch_op.create_check_constraint('ck_results_date_source', "date_source IN ('sample', 'report')")
    with op.batch_alter_table('readings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('removed', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.create_check_constraint('ck_readings_order', 'systolic > diastolic')

    # Exactly the same reading twice says nothing more than once.
    op.execute("""DELETE FROM readings WHERE time IS NOT NULL AND EXISTS (
        SELECT 1 FROM readings AS first WHERE first.id < readings.id
        AND first.person_id = readings.person_id AND first.day = readings.day
        AND first.time = readings.time AND first.systolic = readings.systolic
        AND first.diastolic = readings.diastolic AND first.pulse = readings.pulse)""")
    with op.batch_alter_table('readings', schema=None) as batch_op:
        batch_op.create_index('uq_readings_once', ['person_id', 'day', 'time', 'systolic', 'diastolic', 'pulse'], unique=True, sqlite_where=sa.text('time IS NOT NULL'))

    op.create_table('reading_sources',
    sa.Column('reading_id', sa.Integer(), nullable=False),
    sa.Column('file_id', sa.String(length=16), nullable=False),
    sa.ForeignKeyConstraint(['file_id'], ['reading_files.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['reading_id'], ['readings.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('reading_id', 'file_id')
    )
    with op.batch_alter_table('reading_sources', schema=None) as batch_op:
        batch_op.create_index('ix_reading_sources_file_id', ['file_id'], unique=False)
