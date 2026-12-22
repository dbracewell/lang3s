"""Backfill inheritable includeInKb property defaults onto existing ontology rows.

Revision ID: 0008_backfill_ontology_include_in_kb
Revises: 0007_add_sentence_topics_table
Create Date: 2026-12-22
"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0008_backfill_ontology_include_in_kb"
down_revision: str | Sequence[str] | None = "0007_add_sentence_topics_table"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROPERTY_KEY = "includeInKb"

_DEFAULT_ELIGIBILITY: dict[str, bool] = {
    "Entity": False,
    "Person": True,
    "Spatial_Geographic": True,
    "Artifact": True,
    "Social_And_Collective": True,
    "Work_Of_Art": True,
    "Law": True,
    "Handle": True,
}

_ontology = sa.table(
    "ontology",
    sa.column("name", sa.String),
    sa.column("properties", JSONB),
)


def _property_payload(value: bool) -> dict[str, Any]:
    return {
        "value": value,
        "dataType": "boolean",
        "inherit": True,
        "display": True,
    }


def upgrade() -> None:
    for name, value in _DEFAULT_ELIGIBILITY.items():
        payload = json.dumps({_PROPERTY_KEY: _property_payload(value)})
        op.execute(
            sa.update(_ontology)
            .where(_ontology.c.name == name)
            .where(~_ontology.c.properties.has_key(_PROPERTY_KEY))
            .values(properties=_ontology.c.properties.concat(sa.cast(sa.literal(payload, sa.Text), JSONB)))
        )


def downgrade() -> None:
    for name, value in _DEFAULT_ELIGIBILITY.items():
        default_prop = json.dumps(_property_payload(value))
        op.execute(
            sa.update(_ontology)
            .where(_ontology.c.name == name)
            .where(_ontology.c.properties[_PROPERTY_KEY] == sa.cast(sa.literal(default_prop, sa.Text), JSONB))
            .values(properties=_ontology.c.properties.op("-")(_PROPERTY_KEY))
        )
