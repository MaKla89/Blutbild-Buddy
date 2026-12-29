"""The units in which an account wants to see its values"""

import sqlalchemy as sa
from alembic import op

revision = '0013'
down_revision = '0012'


def upgrade() -> None:
    op.add_column('accounts', sa.Column('units', sa.JSON(), nullable=True))
