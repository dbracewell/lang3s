# Lang3s NLP (`lang3s-nlp`)

High-performance, ontology-grounded Natural Language Processing framework for multilingual document understanding, zero-shot entity extraction, in-document coreference resolution, constituent parse tree analysis, multitask sequence labeling, and frame-based event extraction.

---

## Architecture Overview

```
                                      +-------------------------------+
                                      | Raw Text / Input Document     |
                                      +---------------+---------------+
                                                      |
                                                      v
                                      +-------------------------------+
                                      | Pipeline Core (SpaCy)         |
                                      | - Token / Sentence / POS      |
                                      | - Dependencies & Morphology   |
                                      | - Social Media Regex Matcher  |
                                      +---------------+---------------+
                                                      |
                                                      v
                                      +-------------------------------+
                                      | Neural Embedder               |
                                      | - Chunking & Stride           |
                                      | - Subword / Token Embeddings  |
                                      | - Sentence / Word Pooling     |
                                      +---------------+---------------+
                                                      |
                     +--------------------------------+--------------------------------+
                     |                                |                                |
                     v                                v                                v
       +----------------------------+   +----------------------------+   +----------------------------+
       | GLiNER Zero-Shot NER       |   | Multitask Heavy Tagger     |   | In-Doc Coreference         |
       | - Ontology-seeded labels   |   | - LoRA / DoRA Adapters     |   | - Neural Pairwise Ranker   |
       | - Overlap resolution       |   | - Local Window Attention   |   | - Deterministic Sieve      |
       | - Honorific adjustments    |   | - BIO Sequence Labeling    |   | - Hobbs Constituent Tree   |
       +-------------+--------------+   +-------------+--------------+   +-------------+--------------+
                     |                                |                                |
                     +--------------------------------+--------------------------------+
                                                      |
                                                      v
                                      +-------------------------------+
                                      | Frame Event Extraction        |
                                      | - Lexical Trigger Matching    |
                                      | - Syntactic Argument Roles    |
                                      | - Temporal & Geo Modifiers    |
                                      +---------------+---------------+
                                                      |
                                                      v
                                      +-------------------------------+
                                      | Fully Annotated Document      |
                                      | (Document / TextAnnotation)   |
                                      +-------------------------------+
```

---

## Core Components & Modules

### 1. Schema & Document Representation (`lang3s.nlp.schema`)
The annotation data model structures document text and its linguistic metadata:
- **`Document`**: The primary unit of NLP analysis containing raw text, language code, tokens, sentences, entities, and arbitrary metadata.
- **`Text` & `TextObject`**: High-performance container for textual content and annotations. Index-accelerated span retrieval and subtoken lookup.
- **`TextAnnotation`**: Represents token-, phrase-, sentence-, entity-, or event-level annotations with character/token offsets, grammatical dependencies, embeddings, and cross-reference links (`coref`, `agent`, `patient`).
- **`Topic`**: Topic modeling schemas supporting keywords, similar sentences, entities, and serialized frontend results.
- **`Event`**: Dataclass representing a structured semantic event frame (trigger, agent, patient, complement, time, location).

### 2. Ontology & Taxonomy (`lang3s.nlp.ontology`)
Grounds extracted entities, relations, and classifications in a structured conceptual hierarchy:
- **`Ontology` & `OntologyEntry`**: Hierarchical concept taxonomy with ancestor traversal, leaf checks, and mapping caches.
- **`json_ontology_provider`**: Provider loading concept trees from JSON definitions.
- **`get_ontology()`**: Thread-safe singleton providing system-wide access to the active ontology.

### 3. Language Rules & Morphological Tables (`lang3s.nlp.language`)
Language-specific linguistic knowledge:
- **`Language`**: Base protocol defining pronoun categories, person pronouns, and honorific titles.
- **`EnglishLanguage`**: English pronoun paradigms, person pronoun heuristics (he/she/they), and honorific titles (`Mr`, `Dr`, `Prof`, `President`, etc.).
- **`get_language(code)`**: Language provider factory.

### 4. Neural Embeddings (`lang3s.nlp.embedding`)
- **`Lang3sMultiObjectiveEmbeddingModel`**: Shared trunk transformer encoder with task-specific upper layers (NLI and Search spaces).
- **`Embedder`**: Sliding window tokenizer, chunking engine, batch encoder, and subword-to-word pooling (`EmbeddingResult`).

### 5. Linguistic Preprocessing (`lang3s.nlp.pipeline.spacy`)
- **`CoreLanguageProcessor`**: Singleton managing thread-local spaCy pipelines for English (`en`), Japanese (`ja`), and Spanish (`es`).
- **`SocialMatcher`**: Registered spaCy pipeline factory identifying and tokenizing `#hashtags`, `@mentions`, and web URLs into proper nouns and symbols.
- **`convert_to_lang3s`**: Ingests spaCy tokens, morphology, dependencies, and noun chunks into Lang3s `Document` annotations.

### 6. Named Entity Recognition (`lang3s.nlp.pipeline.ner`)
- **`NamedEntityRecognition`**: Open-vocabulary zero-shot entity extraction powered by GLiNER. Encodes ontology concept labels under `ALL.Entity`, chunks long documents with overlap, resolves span collisions, and attaches pooled embeddings.
- **`ner_pipeline_step`**: Standard pipeline execution step for English documents.

### 7. In-Document Coreference (`lang3s.nlp.pipeline.coref`)
Hybrid coreference resolution system (`HybridCorefPipeline`, run by `coref_pipeline_step`) whose passes share one cluster state, in precision order:
- **Deterministic Sieves**: The speaker/discourse pass and the Stanford-style nominal sieves for exact and relaxed string match, appositives, predicate nominatives, acronyms, demonyms, and head noun match.
- **Neural Antecedent Ranker (`FastCorefRanker`)**: Deep MLP scoring pairwise mention compatibility using semantic embeddings, POS tags, NER classes, gender/animacy agreement, and distance embeddings. Version 2 (the default, `feature_version` in the checkpoint) adds the determiner class, grammatical number, head-token embedding similarity, WordNet-derived nominal classes for non-entity nouns (`nominal_classes.txt`), and a per-anaphor no-antecedent scorer; checkpoints without `feature_version` load as the legacy version 1 with a constant `dummy_score`.
- **Hobbs Pronoun Pass (`hobbs` stage, `HobbsResolver` in `lang3s.nlp.pipeline.coref.hobbs`)**: Jerry Hobbs' (1978) constituent tree search proposes antecedent candidates for pronouns (he/she/it/they/himself) using syntactic dominance, breadth-first traversal, binding theory constraints, and grammatical role salience; the pass merges each pronoun into the first candidate whose cluster agrees with it.

The package root re-exports nothing, so importing it loads neither torch nor spaCy; import names from the module that defines them (for example `lang3s.nlp.pipeline.coref.hybrid` or `lang3s.nlp.pipeline.coref.ranker`). The benchmark, CoNLL metrics, corpus evaluation code, and `coref-eval` CLI (`python -m lang3s.training coref-eval`) live in `lang3s-training` under `lang3s.training.coref.eval`.

### 8. Event Frame Extraction (`lang3s.nlp.pipeline.event`)
- **`EventExtractor`**: Lexicon-grounded event extraction mapping verbal and nominal triggers to semantic roles:
  - **Agents**: Active subjects (`nsubj`), nominal possessors (`poss`), passive agents (`by`).
  - **Patients**: Direct objects (`dobj`/`obj`), passive subjects (`nsubjpass`), frame-specific prepositions.
  - **Complements**: Clausal complements (`xcomp`, `advcl`, `acl`, `oprd`).
  - **Context**: Directly attached temporal and spatial NER entities.

### 9. Multitask Sequence Tagging (`lang3s.nlp.pipeline.heavy_tagger`)
- **`MultiTaskTransformer`**: Multi-objective neural inference engine executing registered prediction heads in batched passes.
- **`SentenceClassificationHead`**: Sentence classification supporting multiclass and multilabel modes with optional DoRA/LoRA sequence adapters and Focal Loss.
- **`TokenClassificationHead`**: Token-level sequence labeling head using Fast Local Window Attention and BIO decoding.
- **`TaskRegistry`**: Discovers, registers, and lazily loads task adapters from disk.

---

## Pipeline Execution

Pipelines are constructed declaratively using `build_pipeline`:

```python
from lang3s.nlp.pipeline.core import build_pipeline
from lang3s.nlp.pipeline.coref.pipeline_step import coref_pipeline_step
from lang3s.nlp.pipeline.event import event_extraction_step
from lang3s.nlp.pipeline.heavy_tagger import heavy_tagger_step
from lang3s.nlp.pipeline.ner import ner_pipeline_step

pipeline = build_pipeline(
    steps=[
        heavy_tagger_step,
        ner_pipeline_step,
        coref_pipeline_step,
        event_extraction_step,
    ],
    task_runner="thread",
    warmup=True,
)

documents = pipeline(["Stephen Miller was elevated to chief of staff. He fumed at the decision."])
doc = documents[0]

for ent in doc.text.entities:
    print(f"Entity: {ent.content} ({ent.value}) Coref: {ent.coref_text}")

for event in doc.text.events:
    print(f"Event: {event.value} Trigger: {event.content} Agent: {event['agent_text']}")
```

---

## Model Downloads & CLI

The package provides a built-in CLI to download necessary pretrained spaCy models and GLiNER checkpoints:

```bash
# Download default English SpaCy model and GLiNER NER model
python -m lang3s.nlp download

# Download specific language models (e.g. English, Spanish, Japanese)
python -m lang3s.nlp download -l en,es,ja

# Download only SpaCy language models without GLiNER
python -m lang3s.nlp download --no-ner

# Download a specific GLiNER model checkpoint
python -m lang3s.nlp download --ner-model urchade/gliner_medium-v2.1
```

---

## Testing & Verification

Run the test suite via `uv`:

```bash
# Run all NLP tests
uv run pytest packages/nlp

# Run code style & lint checks
uv run ruff check packages/nlp
```
