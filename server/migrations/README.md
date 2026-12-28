# Database migrations

Start with an empty PostgreSQL database and a role that can install `citext`
and `pg_trgm`. The fork has its own Alembic history. There is no upgrade path
from an upstream database. Run these commands from `server/`:

```bash
uv run alembic upgrade head
uv run alembic check
```

For subsequent schema changes, update the models and generate a revision:

```bash
uv run alembic revision --autogenerate -m "your message"
uv run task check_migrations
```
