"""Blood pressure readings that a person types in belong to no file"""

import sqlalchemy as sa
from alembic import op

revision = '0015'
down_revision = '0014'


def upgrade() -> None:
    # Building the readings anew also empties the table that depends on them, so its rows wait.
    op.execute("CREATE TEMPORARY TABLE kept_sources AS SELECT reading_id, file_id FROM reading_sources")
    with op.batch_alter_table('readings', schema=None) as batch_op:
        batch_op.alter_column('file_id', existing_type=sa.String(length=16), nullable=True)
    op.execute("""INSERT INTO reading_sources (reading_id, file_id)
        SELECT reading_id, file_id FROM kept_sources
        WHERE NOT EXISTS (SELECT 1 FROM reading_sources AS there
        WHERE there.reading_id = kept_sources.reading_id AND there.file_id = kept_sources.file_id)""")
    op.execute("DROP TABLE kept_sources")
