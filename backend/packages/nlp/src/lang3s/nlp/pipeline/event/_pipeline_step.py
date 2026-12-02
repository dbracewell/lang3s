"""Event extraction pipeline step for Lang3s.

Executes frame-based event extraction using dependency subcategorization rules,
associating triggers with agents, patients, clausal complements, temporal
modifiers, and locations, attaching event annotations to processed documents.
"""

import threading
from typing import Iterable

from lang3s.nlp.pipeline.ner import TextAnnotation
from lang3s.nlp.schema import Metadata, format_source

from ..typedefs import PipelineDocument
from ..versioning import package_version
from ._extractor import EventExtractor

_event_extractor: EventExtractor | None = None
_lock = threading.Lock()


def get_event_extractor() -> EventExtractor:
    """Initialize the shared event extractor singleton if needed."""
    global _event_extractor
    with _lock:
        if _event_extractor is None:
            _event_extractor = EventExtractor()
    return _event_extractor


def event_extraction_step(
    docs: list[PipelineDocument],
    tasks: Iterable[str] | None = None,
) -> None:
    """Extract event frames and attach their arguments to pipeline documents.

    Pipeline step adhering to the `PipelineStep` protocol. Invokes `EventExtractor`
    over each document, filters overlapping or empty frames, attaches argument
    spans, and registers event TextAnnotations with coreference pointers.

    Args:
        docs: List of pipeline documents in the current batch.
        tasks: Optional filter for specific downstream tasks.

    Raises:
        RuntimeError: If `warmpu_event_extractor()` has not been called prior to execution.
    """
    extractor = get_event_extractor()

    for doc in docs:
        text = doc.document.text
        if text is None:
            continue
        events = extractor.extract_events(doc.document)
        for e in events:
            if not e.agent and not e.patient and not e.complement:
                continue

            parts: list[TextAnnotation] = [e.trigger]
            if e.agent:
                parts.append(e.agent)
            if e.patient:
                parts.append(e.patient)
            if e.complement:
                parts.append(e.complement)

            if len(parts) > 1:
                overlap = False
                for i in range(len(parts)):
                    pi = parts[i]
                    for j in range(i + 1, len(parts)):
                        pj = parts[j]
                        if pi.overlaps(pj, ignore_document_id=True):
                            overlap = True
                            break
                    if overlap:
                        break

                if overlap:
                    continue  # Skip this event if any of the parts overlap

            if e.agent:
                e.agent = text.attach_annotation(e.agent, True)
            if e.patient:
                e.patient = text.attach_annotation(e.patient, True)
            if e.complement:
                e.complement = text.attach_annotation(e.complement, True)

            # Context spans may coincide with a core argument; retain the event
            # and the original NER annotation in that case.
            if e.time:
                e.time = text.attach_annotation(e.time, True)
            if e.location:
                e.location = text.attach_annotation(e.location, True)

            new_frame = text.add_annotation(
                source=format_source("event", package_version()),
                type_="event",
                start=e.trigger.start,
                end=e.trigger.end,
                value=e.type_,
                content=e.trigger.content,
                sentence_index=e.trigger.sentence_index,
                mark_dirty=True,
            )
            if e.agent:
                new_frame[Metadata.AGENT] = e.agent.id
                new_frame[Metadata.AGENT_TEXT] = e.agent.content
                new_frame[Metadata.AGENT_COREF_TEXT] = e.agent.coref.content
            if e.patient:
                new_frame[Metadata.PATIENT] = e.patient.id
                new_frame[Metadata.PATIENT_TEXT] = e.patient.content
                new_frame[Metadata.PATIENT_COREF_TEXT] = e.patient.coref.content
            if e.complement:
                new_frame[Metadata.COMPLEMENT] = e.complement.id
                new_frame[Metadata.COMPLEMENT_TEXT] = e.complement.content
                new_frame[Metadata.COMPLEMENT_COREF_TEXT] = e.complement.coref.content
            if e.time:
                new_frame[Metadata.TIME] = e.time.id
                new_frame[Metadata.TIME_TEXT] = e.time.content
            if e.location:
                new_frame[Metadata.LOCATION] = e.location.id
                new_frame[Metadata.LOCATION_TEXT] = e.location.content
