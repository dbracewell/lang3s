"""Default pipeline assembly check for `lang3s.nlp.main`."""

import inspect
from typing import Any

import pytest


def test_main_builds_default_pipeline_with_expected_steps(monkeypatch: pytest.MonkeyPatch):
    import lang3s.nlp.main as nlp_main
    from lang3s.nlp.pipeline.core import build_pipeline
    from lang3s.nlp.pipeline.coref.pipeline_step import coref_pipeline_step
    from lang3s.nlp.pipeline.event import event_extraction_step
    from lang3s.nlp.pipeline.heavy_tagger import heavy_tagger_step
    from lang3s.nlp.pipeline.keyword import keyphrase_extraction_step
    from lang3s.nlp.pipeline.ner import ner_pipeline_step

    calls: list[dict[str, Any]] = []
    sentinel = object()
    signature = inspect.signature(build_pipeline)

    def recorder(*args: Any, **kwargs: Any) -> object:
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        calls.append(dict(bound.arguments))
        return sentinel

    monkeypatch.setattr(nlp_main, "build_pipeline", recorder)
    monkeypatch.setattr(nlp_main, "_default_pipeline", None)

    assert nlp_main._get_default_pipeline() is sentinel  # pyright: ignore[reportPrivateUsage]
    assert len(calls) == 1
    call = calls[0]
    assert call["default_language"] == "en"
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
    assert call["task_runner"] is None
    assert call["warmup"] is False
