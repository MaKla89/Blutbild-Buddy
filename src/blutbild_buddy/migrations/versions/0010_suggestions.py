"""Changes that the assistant suggested"""

import sqlalchemy as sa
from alembic import op

revision = '0010'
down_revision = '0009'


def upgrade() -> None:
    op.add_column('messages', sa.Column('suggestions', sa.JSON(), nullable=True))
