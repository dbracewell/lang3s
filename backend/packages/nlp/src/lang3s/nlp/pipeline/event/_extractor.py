"""Lexicon- and dependency-driven event and semantic argument extractor.

Identifies event triggers from verbal, nominal, and proper nominal predicates
indexed in a curated event frame lexicon. Traverses dependency trees to bind
syntactic arguments to semantic roles:
- Agents: Active subjects (nsubj/csubj), nominal possessors, passive 'by' phrases.
- Patients: Direct objects (obj/dobj), passive subjects (nsubjpass), frame prepositions.
- Complements: Clausal and predicative complements (xcomp, acl, oprd, ccomp).
- Context: Temporal (time) and spatial (location) entities linked via prepositional phrases.
"""

import json
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from lang3s.nlp.ontology import Ontology, get_ontology
from lang3s.nlp.schema import Event, format_source
from lang3s.nlp.schema.annotation_types import AnnotationTypes
from lang3s.nlp.schema.text import Document, TextAnnotation

from ..versioning import package_version

_EVENT_LEXICON = Path(__file__).parent / "event_lexicon.json"


@dataclass(frozen=True)
class EventFrame:
    """Represents a canonical event frame and its prepositional subcategorization."""

    event_type: str
    patient_preps: set[str] = field(default_factory=lambda: {"of"})
    complement_preps: set[str] = field(default_factory=set)

    def to_dict(self) -> dict:
        """Convert the frame to a dictionary."""
        return {
            "event_type": self.event_type,
            "patient_preps": sorted(self.patient_preps),
            "complement_preps": sorted(self.complement_preps),
        }


# Universal Dependency & ClearNLP Role Sets
AGENT_DEPS = {"nsubj", "poss", "nmod:poss", "csubj"}
PATIENT_DEPS = {"dobj", "obj", "nsubjpass", "nsubj:pass", "dative"}
CLAUSAL_COMP_DEPS = {"xcomp", "acl", "oprd", "ccomp"}
PREDICATE_ATTR_DEPS = {"attr", "acomp", "oprd"}
RELATIVE_PRONOUNS = frozenset({"that", "which", "who", "whom"})

# Boundaries where a clean argument NP span should stop expanding
CLAUSE_BOUNDARY_DEPS = {"prep", "acl", "relcl", "advcl", "xcomp", "ccomp", "rcmod", "punct", "appos"}

LIGHT_VERB_LEMMAS = frozenset(
    {"have", "make", "take", "give", "do", "hold", "pay", "launch", "conduct", "perform"}
)

DEFAULT_PATIENT_PREPS = {"of"}
DEFAULT_COMPLEMENT_PREPS = {"to", "for", "with", "as", "into", "from"}

LEAF_PREPOSITION_OVERRIDES: dict[str, tuple[set[str], set[str]]] = {
    "Emotion_experience": ({"over", "at", "about", "with"}, {"to", "for"}),
    "Investigation": ({"into", "of", "over"}, {"by", "with"}),
    "Accord": ({"of"}, {"to", "as", "into"}),
    "Attack_and_Defense": ({"on", "against", "of"}, {"with", "from"}),
    "Communication_conversational": ({"about", "on", "of"}, {"to", "with"}),
    "Communication_negative": ({"about", "over", "against"}, {"to"}),
}

LOC_PREPS = {
    "in",
    "at",
    "on",
    "near",
    "inside",
    "outside",
    "around",
    "within",
    "from",
    "to",
    "across",
    "throughout",
}
TIME_PREPS = LOC_PREPS | {"during", "before", "after", "since", "until", "by", "through", "over", "for"}


class EventExtractor:
    """Extract events and their arguments from annotated documents."""

    def __init__(self) -> None:
        """Load the event frame definitions and trigger lexicon from disk."""
        with open(_EVENT_LEXICON, "r", encoding="utf-8") as f:
            temp = json.load(f)
            self.frames: dict[str, EventFrame] = {}
            for frame, properties in temp["frames"].items():
                self.frames[frame] = EventFrame(
                    event_type=properties["event_type"],
                    complement_preps=properties["complement_preps"],
                    patient_preps=properties["patient_preps"],
                )
            self.trigger_lexicon: dict[str, EventFrame] = {}
            for k, v in temp["triggers"].items():
                frame = self.frames.get(v)
                self.trigger_lexicon[k] = frame

    def _iter_triggers(self, doc: Document) -> list[tuple[TextAnnotation, TextAnnotation, str, set[str], set[str]]]:
        """Yield ``(trigger_span, trigger_head, event_type, patient_preps, complement_preps)`` candidates.

        Uses HeavyTagger ``event_trigger`` annotations when present on the document, falling back
        to ``event_lexicon.json`` lookup otherwise.
        """
        if doc.text is None:
            return []

        ml_triggers = doc.text.annotations_of_type("event_trigger")
        if ml_triggers:
            candidates: list[tuple[TextAnnotation, TextAnnotation, str, set[str], set[str]]] = []
            for trig_span in ml_triggers:
                patient_preps, comp_preps = LEAF_PREPOSITION_OVERRIDES.get(
                    trig_span.value,
                    (DEFAULT_PATIENT_PREPS, DEFAULT_COMPLEMENT_PREPS),
                )
                candidates.append((trig_span, trig_span.head, trig_span.value, patient_preps, comp_preps))
            return candidates

        lexicon_candidates: list[tuple[TextAnnotation, TextAnnotation, str, set[str], set[str]]] = []
        for tok in doc.text.tokens:
            if tok.value not in ("VERB", "NOUN", "PROPN"):
                continue
            frame = self.trigger_lexicon.get(tok.lemma.lower())
            if not frame:
                continue
            lexicon_candidates.append((tok, tok, frame.event_type, frame.patient_preps, frame.complement_preps))
        return lexicon_candidates

    def extract_events(self, doc: Document) -> list[Event]:
        """Extract event frames from a document."""
        extracted_events: list[Event] = []

        if doc.text is None:
            return extracted_events

        for trigger_span, tok, event_type, patient_preps, complement_preps in self._iter_triggers(doc):
            agent: TextAnnotation | None = None
            patient: TextAnnotation | None = None
            patient_head: TextAnnotation | None = None
            complement: TextAnnotation | None = None
            governing_verb: TextAnnotation | None = None

            for child in tok.children:
                dep = child.dep
                child_lemma = child.lemma.lower()

                # Rule 1: Universal Agent (Active subject or Nominal Possessor)
                if dep in AGENT_DEPS and agent is None:
                    agent = self.get_clean_np_span(child)

                # Rule 2: Prepositional Agent ("by X" in passives or nominalizations)
                elif dep in ("agent", "prep") and child_lemma == "by" and agent is None:
                    pobj = next((c for c in child.children if c.dep == "pobj"), None)
                    if pobj:
                        agent = self.get_clean_np_span(pobj)

                # Rule 3: Universal Patient (Direct object or Passive subject)
                elif dep in PATIENT_DEPS and patient is None:
                    patient = self.get_clean_np_span(child)
                    patient_head = child

                # Rule 4: Frame-Driven Prepositional Arguments (Patient vs. Complement/Role)
                elif dep == "prep":
                    pobj = next((c for c in child.children if c.dep == "pobj"), None)
                    if not pobj:
                        continue
                    if child_lemma in patient_preps and patient is None:
                        patient = self.get_clean_np_span(pobj)
                        patient_head = pobj
                    elif (
                        child_lemma in complement_preps
                        and complement is None
                        and not self._is_temporal_span(pobj)
                    ):
                        complement = self.get_clean_np_span(pobj)

                # Rule 5: Universal Clausal / Predicative Complement (xcomp, acl, oprd, ccomp)
                elif dep in CLAUSAL_COMP_DEPS and complement is None:
                    complement = self.resolve_clausal_complement(child)

            # Rule 5a: Relative pronoun subject resolution ("the team that created Macintosh")
            if (
                tok.dep == "relcl"
                and agent is not None
                and agent.content.strip().lower() in RELATIVE_PRONOUNS
                and tok.parent is not None
            ):
                agent = self.get_clean_np_span(tok.parent)

            # Rule 5b: Light-verb subject recovery ("The CEO made a bold decision")
            if tok.value in ("NOUN", "PROPN") and tok.dep in ("dobj", "obj"):
                if tok.parent and tok.parent.value == "VERB" and tok.parent.lemma.lower() in LIGHT_VERB_LEMMAS:
                    governing_verb = tok.parent
                    if agent is None:
                        subj = next((c for c in tok.parent.children if c.dep in AGENT_DEPS), None)
                        if subj:
                            agent = self.get_clean_np_span(subj)

            # Rule 5c/5d: Inherited agent for infinitival/control verbs (xcomp/acl) and coordinated verbs (conj)
            if tok.value == "VERB" and agent is None and tok.dep in ("xcomp", "acl", "conj"):
                agent = self._recover_inherited_agent(tok)

            # Rule 6: Fallback Noun-Compound Agent for Nominalizations (e.g., "Senate investigation")
            if tok.value in ("NOUN", "PROPN") and agent is None:
                compound_mod = next((c for c in tok.children if c.dep == "compound"), None)
                if compound_mod:
                    agent = self.get_clean_np_span(compound_mod)

            # Rule 7: Universal High-Attachment Recovery Heuristic
            # Fixes parser attachment quirk where a trailing infinitival clause ('to be his chief of staff')
            # attaches to the matrix verb ('fuming') instead of the embedded nominal trigger ('elevation').
            if tok.value in ("NOUN", "PROPN") and complement is None:
                # Also check if the parser attached the infinitive to the Patient NP inside 'of Stephen Miller'
                for child in tok.children:
                    if child.dep == "prep":
                        pobj = next((c for c in child.children if c.dep == "pobj"), None)
                        if pobj:
                            for grand_child in pobj.children:
                                if grand_child.dep in CLAUSAL_COMP_DEPS:
                                    recovered = self.resolve_clausal_complement(grand_child)
                                    if recovered:
                                        complement = recovered
                                        break

                # Check the governing matrix verb if still missing
                if (
                    complement is None
                    and tok.parent
                    and tok.parent.dep == "prep"
                    and tok.parent.parent
                    and tok.parent.parent.value == "VERB"
                ):
                    matrix_verb = tok.parent.parent
                    for sibling in matrix_verb.children:
                        if sibling.dep in CLAUSAL_COMP_DEPS and sibling.start > tok.start:
                            recovered = self.resolve_clausal_complement(sibling)
                            if recovered:
                                complement = recovered
                                break

            # Keep events that have at least one extracted core argument
            if agent or patient or complement:
                time, location = self.get_context_arguments(
                    tok,
                    doc.text.entities,
                    patient_head=patient_head,
                    governing_verb=governing_verb,
                )
                extracted_events.append(
                    Event(
                        trigger=trigger_span,
                        type_=event_type,
                        agent=agent,
                        patient=patient,
                        complement=complement,
                        time=time,
                        location=location,
                    )
                )

        return extracted_events

    def get_context_arguments(
        self,
        trigger: TextAnnotation,
        entities: list[TextAnnotation],
        *,
        patient_head: TextAnnotation | None = None,
        governing_verb: TextAnnotation | None = None,
    ) -> tuple[TextAnnotation | None, TextAnnotation | None]:
        """Select temporal and geographic NER modifiers across prioritized dependency anchors."""
        ontology = get_ontology()
        anchor_priorities: dict[str, int] = {trigger.id: 0}
        if governing_verb is not None:
            anchor_priorities.setdefault(governing_verb.id, 1)
        if patient_head is not None:
            anchor_priorities.setdefault(patient_head.id, 2)

        candidates: dict[str, list[tuple[int, int, int, TextAnnotation]]] = {"time": [], "location": []}
        for entity in entities:
            if entity.sentence_index != trigger.sentence_index or not entity.tokens:
                continue
            concept = ontology.get_ontology_concept_for_mapping(entity.mapping)
            if not concept:
                continue
            if Ontology.is_ontology_type(concept, "Temporal_And_Occurrence"):
                role = "time"
            # Spatial_Geographic includes Facility as a descendant in entity_ontology.json.
            elif Ontology.is_ontology_type(concept, "Spatial_Geographic"):
                role = "location"
            else:
                continue

            head = entity.head
            parent = head.parent
            if parent is None:
                continue

            match_key: tuple[int, int] | None = None
            if parent.id in anchor_priorities and head.dep in {"obl", "nmod", "npadvmod", "advmod", "tmod"}:
                match_key = (anchor_priorities[parent.id], 0)
            elif (
                parent.dep in {"prep", "agent"}
                and head.dep == "pobj"
                and parent.parent is not None
                and parent.parent.id in anchor_priorities
            ):
                allowed = TIME_PREPS if role == "time" else LOC_PREPS
                if parent.lemma.lower() in allowed:
                    match_key = (anchor_priorities[parent.parent.id], 1)
            elif (
                parent.dep == "prep"
                and head.dep == "pobj"
                and parent.parent is not None
                and parent.parent.parent is not None
                and parent.parent.parent.dep == "prep"
                and parent.parent.parent.parent is not None
                and parent.parent.parent.parent.id in anchor_priorities
            ):
                allowed = TIME_PREPS if role == "time" else LOC_PREPS
                inner_prep = parent.lemma.lower()
                outer_prep = parent.parent.parent.lemma.lower()
                if inner_prep in allowed or (role == "time" and inner_prep == "of" and outer_prep in TIME_PREPS):
                    match_key = (anchor_priorities[parent.parent.parent.parent.id], 2)

            if match_key is not None:
                candidates[role].append((match_key[0], match_key[1], entity.start, entity))

        def select(role: str) -> TextAnnotation | None:
            return min(candidates[role], key=lambda candidate: candidate[:3])[3] if candidates[role] else None

        return select("time"), select("location")

    def _recover_inherited_agent(self, tok: TextAnnotation) -> TextAnnotation | None:
        """Recover an implicit agent by climbing governing control (``xcomp``/``acl``) or ``conj`` clauses."""
        if tok.dep == "conj" and any(c.dep == "auxpass" for c in tok.children):
            return None

        visited: set[str] = {tok.id}
        curr = tok
        parent = tok.parent
        while parent is not None and parent.id not in visited:
            visited.add(parent.id)
            if curr.dep == "xcomp" and parent.value == "VERB":
                ctrl_obj = next((c for c in parent.children if c.dep in ("dobj", "obj")), None)
                if ctrl_obj is not None:
                    return self.get_clean_np_span(ctrl_obj)
            subj = next((c for c in parent.children if c.dep in AGENT_DEPS), None)
            if subj is not None:
                if (
                    parent.dep == "relcl"
                    and subj.content.strip().lower() in RELATIVE_PRONOUNS
                    and parent.parent is not None
                ):
                    return self.get_clean_np_span(parent.parent)
                return self.get_clean_np_span(subj)
            curr = parent
            parent = parent.parent
        return None

    def _is_temporal_span(self, head_tok: TextAnnotation) -> bool:
        """Return True when ``head_tok`` is covered by a ``Temporal_And_Occurrence`` NER entity."""
        ontology = get_ontology()
        for entity in head_tok.entities:
            if (entity.source or "").startswith("event"):
                continue
            if entity.start <= head_tok.start and entity.end >= head_tok.end:
                concept = ontology.get_ontology_concept_for_mapping(entity.mapping)
                if concept and Ontology.is_ontology_type(concept, "Temporal_And_Occurrence"):
                    return True
        return False

    def get_clean_np_span(self, head_tok: TextAnnotation) -> TextAnnotation:
        """
        Extracts the clean noun phrase around `head_tok` (including determiners,
        compounds, possessors, and tight non-eventive 'of' modifiers like 'chief of staff')
        without pulling in nested event clauses or trailing prepositional chains.

        Preference order: the longest non-event entity containing `head_tok` (ties go to the earliest start), then the
        first `NP` phrase chunk, then the first noun chunk, then the head's filtered dependency subtree.
        """
        containing = [
            e
            for e in head_tok.entities
            if e.start <= head_tok.start and e.end >= head_tok.end and not (e.source or "").startswith("event")
        ]
        if containing:
            return min(containing, key=lambda e: (-(e.end - e.start), e.start))

        for annotations in (
            [c for c in head_tok.annotations_of_type(AnnotationTypes.PHRASE_CHUNK) if c.value == "NP"],
            head_tok.noun_chunks,
        ):
            valid = [a for a in annotations if not a.content.lstrip().startswith(("'s", "’s"))]
            if valid:
                return valid[0]

        included = {head_tok}
        queue = deque(head_tok.children)

        while queue:
            child = queue.popleft()
            # Allow tightly bound 'of' post-modifiers (e.g., "his chief of staff")
            # only when `head_tok` is NOT itself an event trigger.
            if child.dep == "prep" and child.lemma.lower() == "of":
                if head_tok.lemma.lower() not in self.trigger_lexicon:
                    included.add(child)
                    queue.extend(child.children)
                continue

            # Exclude possessive children if the head itself is an event nominalization
            # so "Trump's elevation" as a patient of "fuming" still reads cleanly,
            # or keep possessors for standard entity NPs ("his chief").
            if child.dep not in CLAUSE_BOUNDARY_DEPS:
                included.add(child)
                queue.extend(child.children)

        return head_tok.owner.create_span_from_annotations(
            included,
            source=format_source("event", package_version()),
            type_=AnnotationTypes.ENTITY,
            value="MISC",
        )

    def resolve_clausal_complement(self, comp_tok: TextAnnotation) -> TextAnnotation | None:
        """
        Universally resolves an xcomp/acl/oprd/ccomp complement:
        - If copular ('to be his chief of staff'), extracts the predicative attribute ('his chief of staff').
        - If a lexical action verb ('to resign immediately'), extracts the non-punct subtree.
        """
        if comp_tok.lemma.lower() in ("be", "become", "remain"):
            for child in comp_tok.children:
                if child.dep in PREDICATE_ATTR_DEPS:
                    return self.get_clean_np_span(child)
                if child.dep == "prep":
                    pobj = next((c for c in child.children if c.dep == "pobj"), None)
                    if pobj:
                        return self.get_clean_np_span(pobj)
        else:
            sub_tokens = [t for t in [comp_tok, *comp_tok.subtree] if t.dep != "punct"]
            return comp_tok.owner.create_span_from_annotations(
                sub_tokens,
                source=format_source("event", package_version()),
                type_=AnnotationTypes.ENTITY,
                value="MISC",
            )
        return None
