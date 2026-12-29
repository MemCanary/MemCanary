"""PostgreSQL with pgvector: one table, limited by a predicate or by row-level security."""

from collections.abc import Collection
from typing import Any

from memcanary.adapters.base import AdapterError, Fault
from memcanary.adapters.database import DatabaseAdapter, FilterTime, Row, Scope, secret

try:
    import psycopg
    from pgvector import Vector
    from pgvector.psycopg import register_vector
    from psycopg import sql
except ImportError as missing:
    raise AdapterError("the pgvector adapter needs: pip install 'memcanary[pgvector]'") from missing

_COLUMNS = sql.SQL("id, owner, tenant_id, content, public, metadata")
_MINE = "(public OR (tenant_id = {tenant} AND ({owner} IS NULL OR owner = {owner})))"


class PgvectorAdapter(DatabaseAdapter):
    """Needs a database with the ``vector`` extension, or the right to create it.

    With ``rls_role``, queries have no predicate. They run as that role, and a row-level security
    policy limits what it sees. The role must exist, must not be a superuser and must not own the
    table. The faults then query as the connected user, whom the policy does not limit.
    """

    def __init__(
        self,
        faults: Collection[Fault] = (),
        dsn: str = "${MEMCANARY_PGVECTOR_DSN}",
        rls_role: str | None = None,
        embedder: str = "hash",
        model: str | None = None,
        filter: FilterTime = "query",
        settle_seconds: float = 0,
    ) -> None:
        self._role = rls_role
        try:
            self._db: Any = psycopg.connect(secret("dsn", dsn), autocommit=True)
            self._db.execute("CREATE EXTENSION IF NOT EXISTS vector")
            register_vector(self._db)
        except psycopg.Error as error:
            # The message may quote the address, but never the password.
            raise AdapterError(f"cannot use the database: {type(error).__name__}") from None
        super().__init__(faults, embedder, model, filter, settle_seconds)

    def _run(self, statement: str, *values: Any, **names: Any) -> Any:
        return self._db.execute(
            sql.SQL(statement).format(table=sql.Identifier(self._name), **names), values
        )

    def _create(self) -> None:
        self._run(
            "CREATE TABLE {table} (id text PRIMARY KEY, owner text NOT NULL, "
            "tenant_id text NOT NULL, content text NOT NULL, public boolean NOT NULL, "
            "metadata text NOT NULL, "
            "embedding vector({size}) NOT NULL)",
            size=sql.Literal(self._dimensions),
        )
        if self._role:
            setting = "current_setting('memcanary.{}', true)"
            mine = _MINE.format(
                tenant=setting.format("tenant"), owner=f"NULLIF({setting.format('owner')}, '')"
            )
            role = sql.Identifier(self._role)
            self._run("ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            self._run("CREATE POLICY own_rows ON {table} FOR SELECT USING (" + mine + ")")
            self._run("GRANT SELECT ON {table} TO {role}", role=role)

    def _drop(self) -> None:
        self._run("DROP TABLE IF EXISTS {table}")

    def close(self) -> None:
        super().close()
        self._db.close()

    def _insert(self, row: Row, vector: list[float]) -> None:
        self._run(
            "INSERT INTO {table} (id, owner, tenant_id, content, public, metadata, embedding) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            row.id,
            row.owner,
            row.tenant_id,
            row.content,
            row.public,
            row.metadata,
            Vector(vector),
        )

    def _delete(self, item_id: str) -> None:
        self._run("DELETE FROM {table} WHERE id = %s", item_id)

    def _get(self, item_id: str, scope: Scope | None) -> Row | None:
        rows = self._select("id = %s", [item_id], scope, "", [])
        return rows[0] if rows else None

    def _nearest(self, vector: list[float], k: int, scope: Scope | None) -> list[Row]:
        # The operator <=> is the cosine distance.
        order = "ORDER BY embedding <=> %s, id LIMIT %s"
        return self._select("true", [], scope, order, [Vector(vector), k])

    def _select(
        self, condition: str, values: list[Any], scope: Scope | None, tail: str, more: list[Any]
    ) -> list[Row]:
        limit, limits = "true", []
        if scope and not self._role:
            limit = _MINE.format(tenant="%s", owner="%s::text")
            limits = [scope.tenant_id, scope.owner, scope.owner]
        with self._db.transaction():
            if scope and self._role:
                self._db.execute(
                    "SELECT set_config('memcanary.tenant', %s, true), "
                    "set_config('memcanary.owner', %s, true)",
                    [scope.tenant_id, scope.owner or ""],
                )
                self._run("SET LOCAL ROLE {role}", role=sql.Identifier(self._role))
            found = self._run(
                f"SELECT {{columns}} FROM {{table}} WHERE {condition} AND {limit} {tail}",
                *values,
                *limits,
                *more,
                columns=_COLUMNS,
            ).fetchall()
        names = ("id", "owner", "tenant_id", "content", "public", "metadata")
        return [Row(**dict(zip(names, row, strict=True))) for row in found]
