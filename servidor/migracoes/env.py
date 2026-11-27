"""Ambiente do Alembic:  uv run alembic upgrade head   (usa EXTRATOR_DB_URL ou extrator.db)"""
from alembic import context

from servidor.banco import Base, engine

with engine.connect() as con:
    context.configure(connection=con, target_metadata=Base.metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()
