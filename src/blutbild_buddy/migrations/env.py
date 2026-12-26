from alembic import context

from blutbild_buddy.db import make_engine
from blutbild_buddy.models import Base, UtcDateTime


def render_item(kind, item, _context):
    """Write plain column types, so that a migration never depends on later code."""
    return "sa.DateTime()" if kind == "type" and isinstance(item, UtcDateTime) else False


engine = make_engine(context.config.attributes["database"])
with engine.execution_options(write=True).connect() as connection:
    context.configure(
        connection=connection, target_metadata=Base.metadata, render_as_batch=True,
        transactional_ddl=True, render_item=render_item,
    )
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
