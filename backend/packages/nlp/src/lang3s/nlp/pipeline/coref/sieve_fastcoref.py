"""Pluggable ``fastcoref`` backend adapter for the hybrid coreference pipeline's ``neural`` stage.

Supports ``biu-nlp/f-coref`` (``FCoref``) and ``biu-nlp/lingmess-coref`` (``LingMessCoref``) via the optional
``lang3s-nlp[fastcoref]`` dependency. Neither ``fastcoref`` nor ``torch`` is imported until
``FastCorefBackend.load`` is called.
"""

from __future__ import annotations

import importlib
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from lang3s.nlp.schema import Document

    from .sieve_mentions import SieveMention
    from .sieve_state import CorefState

__all__ = [
    "FCOREF_MODEL",
    "LINGMESS_MODEL",
    "FastCorefBackend",
    "fastcoref_neural_pass",
]

FCOREF_MODEL = "biu-nlp/f-coref"
LINGMESS_MODEL = "biu-nlp/lingmess-coref"
_MODEL_CLASSES: dict[str, str] = {
    FCOREF_MODEL: "FCoref",
    LINGMESS_MODEL: "LingMessCoref",
}
_MODEL_CLASS_MODULES: dict[str, tuple[str, str]] = {
    "FCoref": ("fastcoref.coref_models.modeling_fcoref", "FCorefModel"),
    "LingMessCoref": ("fastcoref.coref_models.modeling_lingmess", "LingMessModel"),
}


def _patch_fastcoref_for_transformers_v5(class_name: str) -> None:
    """Apply minimal compatibility shims for ``fastcoref`` models under ``transformers>=5``.

    1. ``FCorefModel`` and ``LingMessModel`` call ``init_weights()`` instead of ``post_init()``,
       leaving ``all_tied_weights_keys`` unset when ``from_pretrained`` finalizes loading.
    2. ``LingMessModel`` builds a ``LongformerModel`` via ``AutoModel.from_config(config)``;
       under ``transformers>=5`` SDPA is the default, which ``LongformerModel`` does not support,
       so default ``config._attn_implementation`` to ``"eager"`` when unset.
    """
    target = _MODEL_CLASS_MODULES.get(class_name)
    if target is None:
        return
    module_name, model_attr = target
    try:
        mod = importlib.import_module(module_name)
    except ModuleNotFoundError:
        return
    model_cls = getattr(mod, model_attr, None)
    if model_cls is None:
        return
    if not hasattr(model_cls, "all_tied_weights_keys"):
        model_cls.all_tied_weights_keys = {}
    if class_name == "LingMessCoref" and not getattr(model_cls, "_lang3s_eager_attn_patched", False):
        orig_init = model_cls.__init__

        def _patched_init(self: Any, config: Any, *args: Any, **kwargs: Any) -> None:
            if getattr(config, "_attn_implementation", None) is None:
                config._attn_implementation = "eager"
            orig_init(self, config, *args, **kwargs)

        model_cls.__init__ = _patched_init
        model_cls._lang3s_eager_attn_patched = True


class _FastCorefPrediction(Protocol):
    def get_clusters(self, as_strings: bool = True) -> Sequence[Sequence[tuple[int, int]]]: ...


class _FastCorefModel(Protocol):
    def predict(
        self, texts: list[list[str]], is_split_into_words: bool = False
    ) -> Sequence[_FastCorefPrediction]: ...


class FastCorefBackend:
    """Adapter around a ``fastcoref`` model (``FCoref`` or ``LingMessCoref``)."""

    def __init__(self, model: _FastCorefModel, model_name: str = FCOREF_MODEL) -> None:
        self.model = model
        self.model_name = model_name

    @classmethod
    def load(cls, model_name: str = FCOREF_MODEL, device: str = "cpu") -> FastCorefBackend:
        """Lazily import ``fastcoref`` and load the requested model.

        Args:
            model_name: One of ``biu-nlp/f-coref`` or ``biu-nlp/lingmess-coref``.
            device: Torch device string passed through to ``fastcoref``.

        Raises:
            ValueError: If ``model_name`` is not a supported ``fastcoref`` model.
            ImportError: If the optional ``fastcoref`` package is not installed.
        """
        class_name = _MODEL_CLASSES.get(model_name)
        if class_name is None:
            supported = ", ".join(sorted(_MODEL_CLASSES))
            raise ValueError(f"Unsupported fastcoref model {model_name!r}; expected one of: {supported}")
        try:
            fastcoref = importlib.import_module("fastcoref")
        except ModuleNotFoundError as exc:
            raise ImportError(
                "The 'fastcoref' package is required for the fastcoref neural coreference backend. "
                "Install the optional extra 'lang3s-nlp[fastcoref]'."
            ) from exc
        _patch_fastcoref_for_transformers_v5(class_name)
        model_cls: Any = getattr(fastcoref, class_name)
        model: _FastCorefModel = model_cls(model_name_or_path=model_name, device=device)
        return cls(model=model, model_name=model_name)

    def predict_clusters(self, words: list[str]) -> list[list[tuple[int, int]]]:
        """Run ``fastcoref`` on pre-tokenized words and return token-span clusters."""
        preds = self.model.predict(texts=[words], is_split_into_words=True)
        if not preds:
            return []
        raw_clusters = preds[0].get_clusters(as_strings=False)
        return [[(int(start), int(end)) for start, end in cluster] for cluster in raw_clusters]


def _align_span(
    span: tuple[int, int],
    by_span: dict[tuple[int, int], int],
    mentions_with_head: list[SieveMention],
) -> int | None:
    """Map a predicted ``(start, end)`` token span to a ``SieveMention`` index.

    Uses an exact ``(start, end)`` match first, falling back to a mention whose
    head token index (``mention.head.start``) lies inside ``[start, end)``.
    """
    exact = by_span.get(span)
    if exact is not None:
        return exact
    start, end = span
    if end <= start:
        return None
    candidates = [
        mention
        for mention in mentions_with_head
        if mention.head is not None and start <= mention.head.start < end
    ]
    if not candidates:
        return None
    span_len = end - start
    best = min(candidates, key=lambda m: (abs((m.end - m.start) - span_len), m.index))
    return best.index


def fastcoref_neural_pass(state: CorefState, document: Document, backend: FastCorefBackend) -> None:
    """Merge singleton non-pronoun mentions into compatible clusters predicted by ``backend``.

    Skips pronouns (left to ``hobbs_pronoun_pass``) and mentions flagged by ``ambiguous_surname``.
    Only singleton non-pronoun mentions are merged into an earlier compatible cluster from the
    same predicted cluster, enforcing every ``CorefState.can_merge`` constraint.
    """
    if document.text is None:
        return
    words = [token.content for token in document.text.tokens]
    if not words:
        return

    by_span: dict[tuple[int, int], int] = {}
    mentions_with_head: list[SieveMention] = []
    for mention in state.mentions:
        by_span.setdefault((mention.start, mention.end), mention.index)
        if mention.head is not None:
            mentions_with_head.append(mention)

    predicted_clusters = backend.predict_clusters(words)
    if not predicted_clusters:
        return
    from .sieve_head_match import ambiguous_surname

    for cluster in predicted_clusters:
        indices = sorted(
            {
                idx
                for span in cluster
                if (idx := _align_span(span, by_span, mentions_with_head)) is not None
            }
        )
        eligible: list[int] = []
        for idx in indices:
            mention = state.mentions[idx]
            if mention.is_pronoun:
                continue
            if ambiguous_surname(state, mention):
                continue
            eligible.append(idx)

        for pos, idx in enumerate(eligible):
            if pos == 0:
                continue
            if len(state.cluster_of(idx).mentions) != 1:
                continue
            for anchor in eligible[:pos]:
                if state.find(anchor) != state.find(idx) and state.can_merge(anchor, idx):
                    state.merge(anchor, idx)
                    break
