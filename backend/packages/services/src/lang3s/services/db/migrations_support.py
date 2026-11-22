"""Autogenerate filters for the Alembic migrations in ``backend/packages/services/migrations``.

Autogenerate compares the models with the reflected database. Two kinds of database objects have no model and must
not show up as drops: the ``text_annotations_part_<N>`` hash partitions that ``create_schema`` makes (including the
per-partition clones Postgres makes of the self-referencing ``text_annotations.sentence_id`` foreign key, each
referring to a ``text_annotations_part_<N>`` table), and relations owned by an extension such as ``pgroonga`` or
``vector``.
"""

import re
from collections.abc import Callable, Collection
from typing import Any

from sqlalchemy import Connection, text

PARTITION_TABLE = re.compile(r"text_annotations_part_\d+")

EXTENSION_OWNED_RELATIONS = text(
    "SELECT c.relname FROM pg_catalog.pg_depend d "
    "JOIN pg_catalog.pg_class c ON d.classid = 'pg_catalog.pg_class'::regclass AND d.objid = c.oid "
    "WHERE d.deptype = 'e' AND d.refclassid = 'pg_catalog.pg_extension'::regclass "
    "AND c.relnamespace = current_schema()::regnamespace"
)

IncludeObject = Callable[[Any, str | None, str, bool, Any], bool]


def extension_owned_relations(conn: Connection) -> set[str]:
    """Names of the relations (tables, indexes, sequences, views) in the current schema owned by an extension."""
    return {str(name) for name in conn.execute(EXTENSION_OWNED_RELATIONS).scalars()}


def _referred_table_name(constraint: Any) -> str | None:
    """The referred table of a foreign key constraint, read from its first element's target string.

    ``target_fullname`` is ``[schema.]table.column`` and is available even when the referred table is not in the
    MetaData, where ``referred_table`` would raise.
    """
    elements = getattr(constraint, "elements", None)
    if not elements:
        return None
    target = getattr(elements[0], "target_fullname", None)
    if not isinstance(target, str):
        return None
    parts = target.split(".")
    return parts[-2] if len(parts) >= 2 else None


def make_include_object(extension_owned: Collection[str] | Callable[[], Collection[str]]) -> IncludeObject:
    """Build an Alembic ``include_object`` hook that skips reflected partitions, their FKs, and extension objects.

    ``extension_owned`` is either the extension-owned relation names or a zero-argument callable returning them. A
    callable is called lazily, at most once, on the first reflected object that needs it, so building the hook runs
    no query and a plain upgrade or downgrade (which never calls ``include_object``) never runs one either.
    """
    cache: list[frozenset[str]] = [] if callable(extension_owned) else [frozenset(extension_owned)]

    def owned() -> frozenset[str]:
        if not cache:
            assert callable(extension_owned)
            cache.append(frozenset(extension_owned()))
        return cache[0]

    def include_object(obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any) -> bool:
        if not reflected:
            return True
        if type_ == "table" and compare_to is None and name is not None and PARTITION_TABLE.fullmatch(name):
            return False
        if type_ == "foreign_key_constraint":
            referred = _referred_table_name(obj)
            if referred is not None and PARTITION_TABLE.fullmatch(referred):
                return False
        names = owned()
        if type_ in ("table", "index") and name in names:
            return False
        table = getattr(obj, "table", None)
        return getattr(table, "name", None) not in names

    return include_object
