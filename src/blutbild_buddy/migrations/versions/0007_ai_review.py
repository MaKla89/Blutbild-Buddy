"""Answers of the language model in the review, and what was saved because of them"""

import sqlalchemy as sa
from alembic import op

revision = '0007'
down_revision = '0006'


def upgrade() -> None:
    op.add_column('entries', sa.Column('ai', sa.JSON(), nullable=True))
    op.add_column('results', sa.Column('ai', sa.Boolean(), nullable=True))
    op.add_column('findings', sa.Column('ai', sa.Boolean(), nullable=True))
