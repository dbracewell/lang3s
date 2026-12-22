"""End-to-end probe evaluator comparing lexicon fallback vs. HeavyTagger ``event_trigger`` extraction.

Runs ``core_nlp`` -> ``Embedder`` -> ``pre_coref_steps()`` -> ``event_extraction_step``
on probe sentences using production ``event_extraction_step`` directly.
"""

from __future__ import annotations

import click

from lang3s.nlp.pipeline.core import annotate_parsed, pre_coref_steps
from lang3s.nlp.pipeline.event import event_extraction_step
from lang3s.nlp.pipeline.ner import ner_pipeline_step
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata

E2E_PROBES: list[str] = [
    "She had a car for five years.",
    "She had a baby girl at St. Mary's Hospital last Tuesday.",
    "She had already left the building before the storm started.",
    "The CEO made a bold decision to resign from the board on Friday.",
    "The company built a new factory in Austin last year.",
    "Police launched an investigation into the fraud in New York on Monday.",
    "The senate approved the agreement after hours of discussion in Washington.",
    "Apple bought the startup for two billion dollars in 2024.",
    "Soldiers defended the bridge during the attack in northern France.",
    "In October 1981, Islambouli assassinated President Anwar Sadat during a military parade in Cairo.",
    "Trump is fuming over the elevation of Stephen Miller to be his chief of staff.",
]


def _make_probe_docs(prefix: str) -> list[Document]:
    docs = [
        Document.create_text_document(
            document_id=f"{prefix}-{idx}",
            document_title=f"{prefix}-{idx}",
            document_metadata={"language": "en"},
            text_content=text,
        )
        for idx, text in enumerate(E2E_PROBES)
    ]
    core_nlp("en", docs)
    return docs


def _fmt_event(
    trigger: str,
    etype: str,
    agent: str | None,
    patient: str | None,
    complement: str | None,
    time: str | None,
    location: str | None,
) -> str:
    parts = [f"{trigger} [{etype}]"]
    if agent:
        parts.append(f"agent={agent!r}")
    if patient:
        parts.append(f"patient={patient!r}")
    if complement:
        parts.append(f"comp={complement!r}")
    if time:
        parts.append(f"time={time!r}")
    if location:
        parts.append(f"loc={location!r}")
    return " | ".join(parts)


@click.command("event-eval-e2e")
def event_eval_e2e_cli() -> None:
    """Compare lexicon-only fallback vs. HeavyTagger ``event_trigger`` extraction end-to-end."""
    lexicon_docs = _make_probe_docs("lex")
    annotate_parsed(lexicon_docs, [ner_pipeline_step, event_extraction_step])

    ml_docs = _make_probe_docs("ml")
    annotate_parsed(ml_docs, [*pre_coref_steps(), event_extraction_step])

    for text, lex_doc, ml_doc in zip(E2E_PROBES, lexicon_docs, ml_docs, strict=True):
        click.echo(f"\nSENTENCE: {text}")
        if ml_doc.text is None or lex_doc.text is None:
            continue
        ents = [f"{e.content}[{e.value}]" for e in ml_doc.text.entities if not (e.source or "").startswith("event")]
        click.echo(f"  NER:     {', '.join(ents) or '(none)'}")

        for label, doc in (("LEXICON", lex_doc), ("ML+DEP ", ml_doc)):
            assert doc.text is not None
            events = [a for a in doc.text.annotations if a.type_ == AnnotationTypes.EVENT]
            click.echo(f"  {label}:")
            if not events:
                click.echo("    (none)")
            for ev in events:
                click.echo(
                    "    "
                    + _fmt_event(
                        ev.content,
                        ev.value,
                        ev.get(Metadata.AGENT_TEXT),
                        ev.get(Metadata.PATIENT_TEXT),
                        ev.get(Metadata.COMPLEMENT_TEXT),
                        ev.get(Metadata.TIME_TEXT),
                        ev.get(Metadata.LOCATION_TEXT),
                    )
                )


if __name__ == "__main__":
    event_eval_e2e_cli()
