"""Story 158, criterion 4: Alembic migration 0008 backfills includeInKb on existing ontology rows."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import alembic.op as alembic_op
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.dialects import postgresql

SERVICES_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = SERVICES_DIR / "alembic.ini"
REVISION_ID = "0008_backfill_ontology_include_in_kb"

EXPECTED_DEFAULTS: dict[str, bool] = {
    "Entity": False,
    "Person": True,
    "Spatial_Geographic": True,
    "Artifact": True,
    "Social_And_Collective": True,
    "Work_Of_Art": True,
    "Law": True,
    "Handle": True,
}


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))


def _revision() -> Any:
    rev = _script().get_revision(REVISION_ID)
    assert rev is not None, f"missing migration revision {REVISION_ID}"
    return rev


def _compile_pg(stmt: Any) -> tuple[str, dict[str, Any]]:
    compiled = stmt.compile(dialect=postgresql.dialect())
    # Also ensure the statement compiles with literal_binds=True for Alembic offline mode.
    stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    return " ".join(str(compiled).split()), dict(compiled.params)


def test_migration_0008_is_linear_single_head():
    script = _script()
    rev = _revision()
    assert rev.down_revision == "0007_add_sentence_topics_table"
    heads = script.get_heads()
    assert len(heads) == 1, heads


def test_migration_0008_upgrade_backfills_defaults_without_overwriting_existing(monkeypatch: pytest.MonkeyPatch):
    rev = _revision()
    executed: list[tuple[str, dict[str, Any]]] = []

    def _capture_execute(stmt: Any, *_args: Any, **_kwargs: Any) -> MagicMock:
        executed.append(_compile_pg(stmt))
        return MagicMock()

    monkeypatch.setattr(alembic_op, "execute", _capture_execute)
    rev.module.upgrade()

    assert len(executed) == len(EXPECTED_DEFAULTS)

    seen: dict[str, dict[str, Any]] = {}
    for sql, params in executed:
        assert sql.startswith("UPDATE ontology SET properties="), sql
        # Concatenates into existing properties rather than replacing the column.
        assert "ontology.properties || " in sql, sql
        # Guards against overwriting any row that already has an explicit includeInKb property.
        assert "NOT (ontology.properties ? " in sql, sql
        assert "includeInKb" in params.values(), params

        # Find target concept name and JSONB payload from bind params.
        name_vals = [v for v in params.values() if isinstance(v, str) and v in EXPECTED_DEFAULTS]
        payload_vals: list[dict[str, Any]] = []
        for v in params.values():
            if isinstance(v, dict) and "includeInKb" in v:
                payload_vals.append(v)
            elif isinstance(v, str) and v.startswith("{"):
                parsed = json.loads(v)
                if isinstance(parsed, dict) and "includeInKb" in parsed:
                    payload_vals.append(parsed)
        assert len(name_vals) == 1, (sql, params)
        assert len(payload_vals) == 1, (sql, params)
        seen[name_vals[0]] = payload_vals[0]["includeInKb"]

    assert set(seen) == set(EXPECTED_DEFAULTS)
    for name, expected_value in EXPECTED_DEFAULTS.items():
        assert seen[name] == {
            "value": expected_value,
            "dataType": "boolean",
            "inherit": True,
            "display": True,
        }, name


def test_migration_0008_downgrade_removes_only_matching_default_entries(monkeypatch: pytest.MonkeyPatch):
    rev = _revision()
    executed: list[tuple[str, dict[str, Any]]] = []

    def _capture_execute(stmt: Any, *_args: Any, **_kwargs: Any) -> MagicMock:
        executed.append(_compile_pg(stmt))
        return MagicMock()

    monkeypatch.setattr(alembic_op, "execute", _capture_execute)
    rev.module.downgrade()

    assert len(executed) == len(EXPECTED_DEFAULTS)
    for sql, params in executed:
        assert sql.startswith("UPDATE ontology SET properties=(ontology.properties - "), sql
        assert "includeInKb" in params.values(), params
