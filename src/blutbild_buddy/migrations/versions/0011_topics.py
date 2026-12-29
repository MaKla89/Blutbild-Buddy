"""What a conversation is about"""

import sqlalchemy as sa
from alembic import op

revision = '0011'
down_revision = '0010'


def upgrade() -> None:
    op.add_column('conversations', sa.Column('topic', sa.JSON(), nullable=True))
