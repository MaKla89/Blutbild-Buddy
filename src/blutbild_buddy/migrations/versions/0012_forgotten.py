"""What the assistant did not remember any more for an answer"""

import sqlalchemy as sa
from alembic import op

revision = '0012'
down_revision = '0011'


def upgrade() -> None:
    op.add_column('messages', sa.Column('forgotten', sa.JSON(), nullable=True))
