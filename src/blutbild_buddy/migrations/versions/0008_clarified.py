"""Results that a doctor has explained"""

import sqlalchemy as sa
from alembic import op

revision = '0008'
down_revision = '0007'


def upgrade() -> None:
    op.add_column('results', sa.Column('clarified', sa.JSON(), nullable=True))
