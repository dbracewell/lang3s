"""Hybrid coreference resolution: precision-ordered sieves, ``fastcoref`` neural backend and Hobbs pronoun resolution.

The package re-exports nothing, so importing it loads neither torch nor spaCy. Import names from the module that
defines them, for example ``from lang3s.nlp.pipeline.coref.pipeline_step import coref_pipeline_step``. The benchmark,
CoNLL metrics and corpus evaluation code live in the ``eval`` subpackage.
"""
