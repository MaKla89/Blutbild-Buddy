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

    # Only now: building the readings anew would also empty a table that depends on them.
    op.create_table('reading_sources',
    sa.Column('reading_id', sa.Integer(), nullable=False),
    sa.Column('file_id', sa.String(length=16), nullable=False),
    sa.ForeignKeyConstraint(['file_id'], ['reading_files.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['reading_id'], ['readings.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('reading_id', 'file_id')
    )
    op.create_index('ix_reading_sources_file_id', 'reading_sources', ['file_id'], unique=False)

    # Exactly the same reading twice says nothing more than once. The first one stays, and
    # remembers the files of the others.
    op.execute("""CREATE TEMPORARY TABLE double_readings AS
        SELECT again.id AS id, again.file_id AS file_id, MIN(first.id) AS stays
        FROM readings AS again JOIN readings AS first ON first.person_id = again.person_id
        AND first.day = again.day AND first.time = again.time
        AND first.systolic = again.systolic AND first.diastolic = again.diastolic
        AND first.pulse = again.pulse
        GROUP BY again.id HAVING MIN(first.id) < again.id""")
    op.execute("""INSERT INTO reading_sources (reading_id, file_id)
        SELECT DISTINCT double_readings.stays, double_readings.file_id FROM double_readings
        JOIN readings ON readings.id = double_readings.stays
        WHERE readings.file_id != double_readings.file_id""")
    op.execute("DELETE FROM readings WHERE id IN (SELECT id FROM double_readings)")
    op.execute("DROP TABLE double_readings")
    op.create_index('uq_readings_once', 'readings', ['person_id', 'day', 'time', 'systolic', 'diastolic', 'pulse'], unique=True, sqlite_where=sa.text('time IS NOT NULL'))
