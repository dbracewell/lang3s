"""Story 049: the annotation worker imports each pipeline step from its own module and builds the same pipeline.

``init_annotation_worker`` is run with ``build_pipeline`` replaced by a recorder and the ontology provider, ontology
load and listener thread stubbed out, so no database, Redis or model is touched.
"""

import ast
import inspect
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from lang3s.nlp.pipeline.core import build_pipeline
from lang3s.nlp.pipeline.coref.pipeline_step import coref_pipeline_step
from lang3s.nlp.pipeline.event import event_extraction_step
from lang3s.nlp.pipeline.heavy_tagger import heavy_tagger_step
from lang3s.nlp.pipeline.keyword import keyphrase_extraction_step
from lang3s.nlp.pipeline.ner import ner_pipeline_step
from lang3s.services.apps import annotation as annotation_app

ANNOTATION_PY = Path(__file__).resolve().parents[1] / "src" / "lang3s" / "services" / "apps" / "annotation.py"


def test_annotation_does_not_import_from_pipeline_package():
    tree = ast.parse(ANNOTATION_PY.read_text(encoding="utf-8"), filename=str(ANNOTATION_PY))
    hits = [
        f"annotation.py:{node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "lang3s.nlp.pipeline"
    ]
    assert hits == [], f"lang3s.services.apps.annotation imports from the lang3s.nlp.pipeline package: {hits}"


def test_init_annotation_worker_builds_same_pipeline(monkeypatch: pytest.MonkeyPatch):
    calls: list[dict[str, Any]] = []
    sentinel = object()
    signature = inspect.signature(build_pipeline)

    def recorder(*args: Any, **kwargs: Any) -> object:
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        calls.append(dict(bound.arguments))
        return sentinel

    thread_cls = MagicMock()
    monkeypatch.setattr(annotation_app, "build_pipeline", recorder)
    monkeypatch.setattr(annotation_app, "pipeline", None)
    monkeypatch.setattr(annotation_app, "register_ontology_provider", MagicMock())
    monkeypatch.setattr(annotation_app, "get_ontology", MagicMock())
    monkeypatch.setattr(annotation_app, "Thread", thread_cls)
    monkeypatch.setattr(annotation_app, "get_local_logger", lambda: MagicMock())

    annotation_app.init_annotation_worker()

    assert annotation_app.pipeline is sentinel
    assert len(calls) == 1
    call = calls[0]
    steps = list(call["steps"])
    expected = [
        heavy_tagger_step,
        ner_pipeline_step,
        coref_pipeline_step,
        event_extraction_step,
        keyphrase_extraction_step,
    ]
    assert len(steps) == len(expected)
    assert all(got is want for got, want in zip(steps, expected, strict=True)), steps
    assert call["task_runner"] == "process"
    assert call["warmup"] is True
    assert call["default_language"] == "en"
    # The listener thread was created but stubbed, so nothing real started.
    thread_cls.assert_called_once()
