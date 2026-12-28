from alembic import context
from app.db import Base, make_engine
import app.models  # noqa: F401

config = context.config
target_metadata = Base.metadata

if context.is_offline_mode():
    raise RuntimeError("Offline migrations are not supported")
else:
    engine = make_engine()
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
