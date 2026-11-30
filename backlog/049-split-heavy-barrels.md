status: approved
approved_by: David Bracewell
approved_hash: aff54a89149b76c06ca5ca070fc9fefadd41a3048c1bad4ce0f6c848b0d3a1c7

# 049-split-heavy-barrels Importing one pipeline step or clusterer does not load unrelated heavy libraries
Depends on: 047-private-module-convention

## User story
As a Lang3s backend developer, I want importing one module from `lang3s.nlp.pipeline` or `lang3s.ml.cluster` to load only the libraries that module uses, so that a light import such as `lang3s.nlp.pipeline.typedefs` or the `Cluster` base class does not pay for GLiNER, scikit-learn, or umap.

## Acceptance criteria
- [ ] In a fresh interpreter, importing `lang3s.nlp.pipeline.typedefs` does not put `gliner` or `sklearn` in `sys.modules`.
- [ ] In a fresh interpreter, importing `lang3s.nlp.pipeline.coref` does not put `gliner` in `sys.modules`.
- [ ] `lang3s/nlp/pipeline/__init__.py` re-exports no names. `lang3s.nlp.main` and `lang3s.services.apps.annotation` import each pipeline step and `build_pipeline` from its own module, and build the same pipelines as today.
- [ ] The `lang3s.ml.cluster` modules drop their leading underscore (`base`, `hierarchical`, `offline`, `online`) and `lang3s/ml/cluster/__init__.py` re-exports no names.
- [ ] In a fresh interpreter, importing `lang3s.ml.cluster.base` does not put `sklearn` or `umap` in `sys.modules`, and importing `lang3s.ml.cluster.online` does not put `umap` in `sys.modules`.
- [ ] No backend source or test file imports a name from the `lang3s.nlp.pipeline` or `lang3s.ml.cluster` package itself, or from a `lang3s.ml.cluster._` module.

## Out of scope
- `__init__.py` re-exports whose modules all need the same heavy library (`ml.layer`, `ml.loss`, `ml.augmentation`, `ml.decomposition`, `ml.agent`, `nlp.language`, `nlp.schema`, `nlp.utils`).
- The single-name re-exports in `nlp.pipeline.coref` and `nlp.pipeline.event`.
- Making modules lazy-load their own dependencies (for example `transformers` through `lang3s.nlp.embedding`).
- Lint configuration.
