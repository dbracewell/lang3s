status: approved
approved_by: David Bracewell
approved_hash: 5e7e2d977d657d3ab5397f2be821d91fdf98a9f5b80a3c34d9d3b467ec33d5e2

# 047-private-module-convention Document when backend packages hide modules behind an underscore prefix
Depends on: none

## User story
As a Lang3s backend developer, I want a written rule for when a package should prefix its modules with `_` and export its public API from `__init__.py`, so that packages expose a stable import path without making callers load heavy dependencies just to get a constant or a small class.

## Acceptance criteria
- [ ] The "Backend conventions" section of `AGENTS.md` (`CLAUDE.md` is a symlink to it) says that a package whose modules import only the standard library, pydantic, and other lightweight `lang3s` modules should name its modules with a leading underscore (for example `_job.py`) and re-export its public names from `__init__.py` with `__all__`.
- [ ] The rule says that an `__init__.py` must not re-export modules that load heavy dependencies (for example torch, numpy, scikit-learn, umap, spaCy, GLiNER, transformers, or pydantic-ai) that its other exported names do not need. Such a package keeps public module names and callers import from the module, so that importing one name never loads a library that name does not use.
- [ ] The rule says that code outside a package imports from the package (`from lang3s.core.schema import Job`), never from one of its `_` modules, and that only tests in the same backend package may import a `_` module directly.
- [ ] The rule says the convention applies to new packages and to existing packages when they are next refactored, and that no mass rename is required.

## Out of scope
- Renaming modules in any existing package.
- Changing existing barrels that break the rule (`nlp.pipeline`, `ml.cluster`); story 049 does that.
- Lint or import-linter configuration, including ruff `PLC2701`.
- Frontend conventions.
