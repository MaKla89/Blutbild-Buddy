"""A BMI that a doctor has explained"""

import sqlalchemy as sa
from alembic import op

revision = '0017'
down_revision = '0016'


def upgrade() -> None:
    op.add_column('people', sa.Column('bmi_clarified', sa.JSON(), nullable=True))
