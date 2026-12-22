"""LLM-based event trigger distillation and targeted synthetic data generation.

Uses Lang3s's configured ``lang3s.ml.agent.get_agent`` (Pydantic AI) with structured
outputs to produce BIO-tagged CoNLL training data targeting the leaf categories in
``verb_ontology.json``.

Supports three modes:
  - ``label``: Annotate real sentences from a text/JSONL file in context.
  - ``polysemous``: Generate contrasting examples for polysemous / light verbs
    (e.g., ``have``, ``make``, ``take``, ``do``, ``go``, ``launch``, ``run``).
  - ``rare-leaves``: Generate diverse examples targeting specific or rare ontology leaves.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import click
import spacy
from pydantic import BaseModel, Field
from spacy.tokens import Doc

from lang3s.ml.agent import get_agent

from .dataset import LabeledSentence, is_eventive_noun, load_leaf_descriptions, write_conll

LIGHT_VERB_LEMMAS = frozenset(
    {"have", "make", "take", "give", "do", "hold", "pay", "conduct", "perform", "carry"}
)

FEW_SHOT_LIGHT_VERB_GUIDE = (
    "EXAMPLES OF CORRECT LIGHT-VERB & AUXILIARY LABELING:\n"
    '- "The CEO made a difficult decision to resign." -> triggers: '
    '[{"trigger_text": "decision", "leaf": "Mental_change"}, {"trigger_text": "resign", "leaf": "Termination"}] '
    "(DO NOT label 'made'.)\n"
    '- "The team had a meeting to discuss the budget." -> triggers: '
    '[{"trigger_text": "meeting", "leaf": "Social_interaction"}, '
    '{"trigger_text": "discuss", "leaf": "Communication_conversational"}] '
    "(DO NOT label 'had'.)\n"
    '- "He had already left before she had a baby." -> triggers: '
    '[{"trigger_text": "left", "leaf": "Self_motion"}, {"trigger_text": "had", "leaf": "Birth"}] '
    "(First 'had' is an auxiliary -> omit; second 'had' means gave birth -> Birth.)\n"
    '- "The artist made a wooden sculpture." -> triggers: '
    '[{"trigger_text": "made", "leaf": "Creation"}] '
    "('sculpture' is a concrete artifact, so 'made' IS the event trigger.)\n"
)

POLYSEMOUS_VERBS: list[tuple[str, str]] = [
    (
        "have",
        "Possession ('had a car'), Birth ('had a baby'), auxiliary/O ('had already left'), "
        "light verb ('had a meeting')",
    ),
    (
        "make",
        "Creation ('made a sculpture'), light verb/O ('made a decision' -> label 'decision'), "
        "Change_of_state ('made it worse')",
    ),
    (
        "take",
        "Possession ('took the money'), light verb/O ('took a look' -> label 'look'), "
        "Self_motion ('took the train')",
    ),
    ("do", "Work ('did the audit'), auxiliary/O ('did not leave' -> label 'leave'), Ingestion ('did drugs')"),
    (
        "go",
        "Self_motion ('went to Paris'), Change_of_state ('went bankrupt'), "
        "auxiliary/O ('going to build' -> label 'build')",
    ),
    (
        "get",
        "Possession ('got a bonus'), Change_of_state ('got sick'), Self_motion ('got home'), "
        "passive auxiliary/O ('got arrested')",
    ),
    (
        "give",
        "Possession ('gave him the keys'), light verb/O ('gave a speech' -> label 'speech'), "
        "Birth ('gave birth')",
    ),
    (
        "launch",
        "Initiation ('launched an investigation' -> label 'investigation' or 'launched'), "
        "Attack_and_Defense ('launched a missile')",
    ),
    ("run", "Self_motion ('ran five miles'), Accord/Employment ('runs the company'), Using ('ran the software')"),
    ("resign", "Termination ('resigned from the board', 'submitted his resignation')"),
    (
        "elevate",
        "Accord ('elevation to chief of staff', 'elevated her to director'), "
        "Caused_motion ('elevated the platform')",
    ),
    ("fume", "Emotion_experience ('fuming over the decision', 'fumed at the delay')"),
]


class TokenTrigger(BaseModel):
    """A single event trigger identified by 0-based token span indices."""

    start_token: int = Field(ge=0, description="0-based inclusive start token index.")
    end_token: int = Field(ge=0, description="0-based inclusive end token index.")
    leaf: str = Field(description="Exact ontology leaf name from the provided list.")


class AnnotatedSentence(BaseModel):
    """Structured trigger annotations for one indexed sentence."""

    sentence_index: int = Field(ge=0, description="Index of the sentence in the prompt batch.")
    triggers: list[TokenTrigger] = Field(default_factory=list)


class LabelBatchResponse(BaseModel):
    """Batch response for labeling real sentences."""

    sentences: list[AnnotatedSentence] = Field(default_factory=list)


class SyntheticTrigger(BaseModel):
    """Exact substring trigger and ontology leaf inside a generated sentence."""

    trigger_text: str = Field(description="Exact verbatim word or phrase as it appears in the sentence.")
    leaf: str = Field(description="Exact ontology leaf name from the provided list.")


class SyntheticExample(BaseModel):
    """One generated sentence with its event trigger annotations."""

    sentence: str = Field(description="A natural, realistic English sentence.")
    triggers: list[SyntheticTrigger] = Field(
        default_factory=list,
        description="All event triggers in the sentence (empty if the sentence has no events).",
    )


class SyntheticBatchResponse(BaseModel):
    """Batch response for synthetic sentence generation."""

    examples: list[SyntheticExample] = Field(default_factory=list)


def _format_ontology_glossary(leaf_descriptions: dict[str, str]) -> str:
    return "\n".join(f"- {leaf}: {desc}" for leaf, desc in leaf_descriptions.items())


def _load_parser() -> spacy.language.Language:
    """Load spaCy's small English parser for light-verb normalization, falling back to blank tokenizer."""
    try:
        return spacy.load("en_core_web_sm", disable=["ner"])
    except OSError:
        return spacy.blank("en")


def normalize_light_verb_labels(
    nlp: spacy.language.Language,
    tokens: list[str],
    labels: list[str],
) -> list[str]:
    """Shift labels off light verbs onto their eventive direct-object nouns.

    When a labeled token is a light verb (e.g., ``made``, ``had``, ``took``, ``gave``)
    governing a direct object whose lemma is an eventive noun (``decision``, ``meeting``,
    ``promise``, ``walk``, ``look``), clears the light verb to ``O`` and transfers the
    label to the eventive noun if it was unlabeled. Concrete objects (``had a baby``,
    ``made a sculpture``, ``took the wallet``) keep the label on the verb.
    """
    if "parser" not in nlp.pipe_names or len(tokens) != len(labels):
        return labels

    doc = Doc(nlp.vocab, words=tokens)
    for _, proc in nlp.pipeline:
        doc = proc(doc)

    fixed = list(labels)
    for tok in doc:
        lbl = fixed[tok.i]
        if not lbl.startswith("B-"):
            continue
        if tok.pos_ != "VERB" or tok.lemma_.lower() not in LIGHT_VERB_LEMMAS:
            continue

        # Check direct object (or passive subject) for an eventive noun
        obj_tok = next(
            (c for c in tok.children if c.dep_ in ("dobj", "obj", "nsubjpass", "nsubj:pass")),
            None,
        )
        if obj_tok is None or obj_tok.pos_ != "NOUN":
            continue
        # Keep genuine Possession on the verb ('took the book', 'had a car') unless the noun is already labeled.
        if lbl == "B-Possession" and fixed[obj_tok.i] == "O":
            continue
        if not is_eventive_noun(obj_tok.lemma_.lower()):
            continue

        # Clear the light verb span
        fixed[tok.i] = "O"
        nxt = tok.i + 1
        while nxt < len(fixed) and fixed[nxt].startswith("I-"):
            fixed[nxt] = "O"
            nxt += 1

        # Transfer the label to the eventive noun if not already labeled
        if fixed[obj_tok.i] == "O":
            fixed[obj_tok.i] = lbl

    return fixed


def _align_synthetic_example(
    nlp: spacy.language.Language,
    example: SyntheticExample,
    valid_leaves: set[str],
) -> LabeledSentence | None:
    """Align substring triggers from a generated example onto spaCy BIO token labels."""
    text = example.sentence.strip()
    if not text:
        return None
    doc = nlp.make_doc(text)
    tokens = [tok.text for tok in doc if not tok.is_space]
    char_spans = [(tok.idx, tok.idx + len(tok.text)) for tok in doc if not tok.is_space]
    if not tokens:
        return None

    labels = ["O"] * len(tokens)
    for trig in example.triggers:
        if trig.leaf not in valid_leaves:
            continue
        needle = trig.trigger_text.strip()
        if not needle:
            continue
        match = re.search(rf"(?i)\b{re.escape(needle)}\b", text)
        if not match:
            continue
        start_c, end_c = match.span()
        matched_indices = [
            idx for idx, (ts, te) in enumerate(char_spans) if te > start_c and ts < end_c
        ]
        if not matched_indices or any(labels[idx] != "O" for idx in matched_indices):
            continue
        labels[matched_indices[0]] = f"B-{trig.leaf}"
        for idx in matched_indices[1:]:
            labels[idx] = f"I-{trig.leaf}"

    labels = normalize_light_verb_labels(nlp, tokens, labels)
    return tokens, labels


def _load_input_sentences(path: Path, limit: int | None = None) -> list[str]:
    sentences: list[str] = []
    with open(path, encoding="utf-8") as fp:
        for raw in fp:
            line = raw.strip()
            if not line:
                continue
            if path.suffix.lower() == ".jsonl":
                obj = json.loads(line)
                text = str(obj.get("text") or obj.get("sentence") or "").strip()
            else:
                text = line
            if text:
                sentences.append(text)
            if limit is not None and len(sentences) >= limit:
                break
    return sentences


async def _run_label_mode(
    sentences: list[str],
    leaf_descriptions: dict[str, str],
    output: Path,
    batch_size: int,
) -> int:
    nlp = _load_parser()
    valid_leaves = set(leaf_descriptions.keys())
    glossary = _format_ontology_glossary(leaf_descriptions)
    agent = get_agent(output_type=LabelBatchResponse)
    total_written = 0

    for batch_start in range(0, len(sentences), batch_size):
        batch = sentences[batch_start : batch_start + batch_size]
        tokenized_batch: list[list[str]] = [
            [tok.text for tok in nlp.make_doc(sent) if not tok.is_space] for sent in batch
        ]
        formatted_sents = "\n".join(
            f"[{i}] " + " ".join(f"{idx}:{tok}" for idx, tok in enumerate(toks))
            for i, toks in enumerate(tokenized_batch)
        )
        prompt = (
            "You are an expert NLP annotator labeling event triggers against a fixed verb ontology.\n\n"
            "ONTOLOGY LEAVES (use ONLY these exact names):\n"
            f"{glossary}\n\n"
            "RULES:\n"
            "1. Label ONLY eventive verbs and eventive nouns (e.g., 'attack', 'decision', 'investigation').\n"
            "2. NEVER label auxiliaries ('had left' -> omit 'had'), copulas ('is', 'was'), or concrete/role nouns "
            "('president', 'senate', 'staff', 'building', 'company').\n"
            "3. For light-verb constructions ('made a decision', 'launched an investigation', 'had a meeting'), "
            "label the eventive noun ('decision', 'investigation', 'meeting'), NOT the light verb.\n"
            "4. Disambiguate polysemous verbs by context ('had a car' -> Possession; 'had a baby' -> Birth).\n\n"
            f"{FEW_SHOT_LIGHT_VERB_GUIDE}\n"
            "SENTENCES (indexed as token_idx:token):\n"
            f"{formatted_sents}\n"
        )
        result = await agent.run(prompt)
        by_idx = {item.sentence_index: item.triggers for item in result.output.sentences}
        conll_batch: list[LabeledSentence] = []
        for i, toks in enumerate(tokenized_batch):
            labels = ["O"] * len(toks)
            for trig in by_idx.get(i, []):
                if trig.leaf not in valid_leaves:
                    continue
                if trig.start_token < 0 or trig.end_token >= len(toks) or trig.end_token < trig.start_token:
                    continue
                span = range(trig.start_token, trig.end_token + 1)
                if any(labels[idx] != "O" for idx in span):
                    continue
                labels[trig.start_token] = f"B-{trig.leaf}"
                for idx in range(trig.start_token + 1, trig.end_token + 1):
                    labels[idx] = f"I-{trig.leaf}"
            labels = normalize_light_verb_labels(nlp, toks, labels)
            conll_batch.append((toks, labels))

        write_conll(conll_batch, output, append=total_written > 0)
        total_written += len(conll_batch)
        click.echo(f"Labeled {total_written}/{len(sentences)} sentences -> {output}")

    return total_written


async def _run_polysemous_mode(
    leaf_descriptions: dict[str, str],
    output: Path,
    per_verb: int,
) -> int:
    nlp = _load_parser()
    valid_leaves = set(leaf_descriptions.keys())
    glossary = _format_ontology_glossary(leaf_descriptions)
    agent = get_agent(output_type=SyntheticBatchResponse)
    total_written = 0

    for verb, guidance in POLYSEMOUS_VERBS:
        prompt = (
            "Generate realistic, varied English sentences (news, business, everyday, historical) demonstrating "
            f"different senses of the verb/word '{verb}' and label ALL event triggers in each sentence.\n\n"
            f"TARGET SENSES TO COVER FOR '{verb}': {guidance}\n\n"
            "ONTOLOGY LEAVES (use ONLY these exact names):\n"
            f"{glossary}\n\n"
            "RULES:\n"
            f"1. Generate exactly {per_verb} diverse sentences evenly covering all senses listed above, "
            f"including auxiliary/non-eventive uses where '{verb}' is NOT labeled.\n"
            "2. Label every eventive verb and eventive noun in each sentence (not just the target verb).\n"
            "3. Never label concrete/role nouns ('president', 'senate', 'staff', 'building') or auxiliaries.\n"
            "4. For light-verb constructions ('made a decision', 'had a meeting', 'took a walk'), "
            "label ONLY the eventive noun, NEVER the light verb.\n\n"
            f"{FEW_SHOT_LIGHT_VERB_GUIDE}"
        )
        result = await agent.run(prompt)
        aligned_batch: list[LabeledSentence] = []
        for ex in result.output.examples:
            aligned = _align_synthetic_example(nlp, ex, valid_leaves)
            if aligned is not None:
                aligned_batch.append(aligned)
        write_conll(aligned_batch, output, append=total_written > 0)
        total_written += len(aligned_batch)
        click.echo(f"Generated {len(aligned_batch)} sentences for '{verb}' (total={total_written})")

    return total_written


async def _run_rare_leaves_mode(
    leaf_descriptions: dict[str, str],
    target_leaves: list[str],
    output: Path,
    per_leaf: int,
) -> int:
    nlp = _load_parser()
    valid_leaves = set(leaf_descriptions.keys())
    glossary = _format_ontology_glossary(leaf_descriptions)
    agent = get_agent(output_type=SyntheticBatchResponse)
    total_written = 0

    for leaf in target_leaves:
        if leaf not in valid_leaves:
            click.echo(f"Skipping unknown leaf: {leaf}", err=True)
            continue
        desc = leaf_descriptions[leaf]
        prompt = (
            f"Generate {per_leaf} realistic, diverse English sentences that naturally contain an event trigger "
            f"belonging to the ontology leaf '{leaf}' ({desc}).\n\n"
            "ONTOLOGY LEAVES (use ONLY these exact names):\n"
            f"{glossary}\n\n"
            "RULES:\n"
            "1. Vary tenses, active/passive voice, verbal and eventive-noun triggers, and domains.\n"
            "2. Label EVERY event trigger in each sentence (not only the target leaf).\n"
            "3. Never label concrete/role nouns ('president', 'senate', 'staff', 'building') or auxiliaries.\n"
            "4. For light-verb constructions ('made a decision', 'had a meeting', 'took a walk'), "
            "label ONLY the eventive noun, NEVER the light verb.\n\n"
            f"{FEW_SHOT_LIGHT_VERB_GUIDE}"
        )
        result = await agent.run(prompt)
        aligned_batch: list[LabeledSentence] = []
        for ex in result.output.examples:
            aligned = _align_synthetic_example(nlp, ex, valid_leaves)
            if aligned is not None:
                aligned_batch.append(aligned)
        write_conll(aligned_batch, output, append=total_written > 0)
        total_written += len(aligned_batch)
        click.echo(f"Generated {len(aligned_batch)} sentences for leaf '{leaf}' (total={total_written})")

    return total_written


@click.command("event-distill-llm")
@click.option(
    "--mode",
    type=click.Choice(["label", "polysemous", "rare-leaves"]),
    required=True,
    help="Distillation mode: label real sentences, generate polysemous-verb contrasts, or top up rare leaves.",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    required=True,
    help="Output CoNLL file path.",
)
@click.option(
    "--ontology-path",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Optional path to verb_ontology.json (defaults to package verb_ontology.json).",
)
@click.option(
    "--input-file",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Input .txt or .jsonl file of real sentences (required for --mode label).",
)
@click.option(
    "--limit",
    type=int,
    default=None,
    help="Maximum number of input sentences to label (for --mode label).",
)
@click.option(
    "--batch-size",
    type=int,
    default=5,
    show_default=True,
    help="Sentences per LLM request (for --mode label).",
)
@click.option(
    "--per-target",
    type=int,
    default=12,
    show_default=True,
    help="Examples to generate per verb (polysemous) or per leaf (rare-leaves).",
)
@click.option(
    "--leaf",
    "leaves",
    multiple=True,
    help="Specific ontology leaf name(s) for --mode rare-leaves (repeatable; defaults to all leaves).",
)
def event_distill_llm_cli(
    mode: str,
    output: Path,
    ontology_path: Path | None,
    input_file: Path | None,
    limit: int | None,
    batch_size: int,
    per_target: int,
    leaves: tuple[str, ...],
) -> None:
    """Distill or generate BIO-tagged event trigger training data using the configured LLM."""
    leaf_descriptions = load_leaf_descriptions(ontology_path)
    if mode == "label":
        if input_file is None:
            raise click.UsageError("--input-file is required when --mode is 'label'.")
        sentences = _load_input_sentences(input_file, limit=limit)
        total = asyncio.run(_run_label_mode(sentences, leaf_descriptions, output, batch_size))
    elif mode == "polysemous":
        total = asyncio.run(_run_polysemous_mode(leaf_descriptions, output, per_verb=per_target))
    else:
        target_leaves = list(leaves) if leaves else list(leaf_descriptions.keys())
        total = asyncio.run(_run_rare_leaves_mode(leaf_descriptions, target_leaves, output, per_leaf=per_target))

    click.echo(f"Done. Wrote {total} BIO-tagged sentences to {output}.")


if __name__ == "__main__":
    event_distill_llm_cli()
