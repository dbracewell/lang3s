status: approved
approved_by: David Bracewell
approved_hash: 09e2edc644fdded09873144469b72af341210ef9248a6eb11cbfab5a1bd9faf7

# 012-nlp-lazy-import Importing the ontology doesn't load the NLP models' libraries
Depends on: 009-ontology-seed

## User story

As a Lang3s developer, I want importing `lang3s.nlp.ontology` (and so running `python -m lang3s.services.db`) to skip importing gliner, spacy, transformers and torch, so that the database commands start quickly and work without the model libraries being loaded.

## Acceptance criteria

- [ ] In a fresh interpreter, `import lang3s.nlp.ontology` leaves `gliner`, `spacy`, `transformers` and `torch` out of `sys.modules`. A test checks this in a subprocess.
- [ ] In a fresh interpreter, `import lang3s.services.db` leaves the same four modules out of `sys.modules`. A test checks this in a subprocess.
- [ ] `from lang3s.nlp import download_models` still works and returns the same function as `lang3s.nlp.download.download_models`. `python -m lang3s.nlp download --help` still exits 0.
- [ ] `lang3s.nlp.__all__` still lists `download_models`, and basedpyright reports no new errors.

## Out of scope

- Changing what `download_models` downloads, or its options.
- Lazy loading inside other `lang3s.nlp` subpackages, such as `pipeline`.
- Changing any service route or the ontology code.
