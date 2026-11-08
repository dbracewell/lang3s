import json
from dataclasses import dataclass, field
from pathlib import Path

from lang3s.nlp.schema import Event
from lang3s.nlp.schema.annotation_types import AnnotationTypes
from lang3s.nlp.schema.text import Document, TextAnnotation

_EVENT_LEXICON = Path(__file__).parent / "event_lexicon.json"


@dataclass(frozen=True)
class EventFrame:
    """Represents a canonical event frame and its prepositional subcategorization."""

    event_type: str
    patient_preps: set[str] = field(default_factory=lambda: {"of"})
    complement_preps: set[str] = field(default_factory=set)

    def to_dict(self) -> dict:
        return {
            "event_type": self.event_type,
            "patient_preps": sorted(self.patient_preps),
            "complement_preps": sorted(self.complement_preps),
        }


# Universal Dependency & ClearNLP Role Sets
AGENT_DEPS = {"nsubj", "poss", "nmod:poss", "csubj"}
PATIENT_DEPS = {"dobj", "obj", "nsubjpass", "nsubj:pass", "dative"}
CLAUSAL_COMP_DEPS = {"xcomp", "advcl", "acl", "relcl", "oprd"}
PREDICATE_ATTR_DEPS = {"attr", "acomp", "oprd"}

# Boundaries where a clean argument NP span should stop expanding
CLAUSE_BOUNDARY_DEPS = {"prep", "acl", "relcl", "advcl", "xcomp", "ccomp", "rcmod", "punct", "appos"}


class EventExtractor:
    def __init__(self):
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

    def extract_events(self, doc: Document) -> list[Event]:
        extracted_events = []

        for tok in doc.text.tokens:
            # Only consider verbs and nouns/proper-nouns as potential event triggers
            if tok.value not in ("VERB", "NOUN", "PROPN"):
                continue

            lemma = tok.lemma.lower()
            frame = self.trigger_lexicon.get(lemma)
            if not frame:
                continue

            event = {
                "trigger": tok,
                "lemma": lemma,
                "pos": tok.value,
                "event_type": frame.event_type,
                "agent": None,
                "patient": None,
                "complement": None,
            }

            for child in tok.children:
                dep = child.dep
                child_lemma = child.lemma.lower()

                # Rule 1: Universal Agent (Active subject or Nominal Possessor)
                if dep in AGENT_DEPS and not event["agent"]:
                    event["agent"] = self.get_clean_np_span(child)

                # Rule 2: Prepositional Agent ("by X" in passives or nominalizations)
                elif dep in ("agent", "prep") and child_lemma == "by" and not event["agent"]:
                    pobj = next((c for c in child.children if c.dep == "pobj"), None)
                    if pobj:
                        event["agent"] = self.get_clean_np_span(pobj)

                # Rule 3: Universal Patient (Direct object or Passive subject)
                elif dep in PATIENT_DEPS and not event["patient"]:
                    event["patient"] = self.get_clean_np_span(child)

                # Rule 4: Frame-Driven Prepositional Arguments (Patient vs. Complement/Role)
                elif dep == "prep":
                    pobj = next((c for c in child.children if c.dep == "pobj"), None)
                    if not pobj:
                        continue
                    if child_lemma in frame.patient_preps and not event["patient"]:
                        event["patient"] = self.get_clean_np_span(pobj)
                    elif child_lemma in frame.complement_preps and not event["complement"]:
                        event["complement"] = self.get_clean_np_span(pobj)

                # Rule 5: Universal Clausal / Predicative Complement (xcomp, acl, advcl, oprd)
                elif dep in CLAUSAL_COMP_DEPS and not event["complement"]:
                    event["complement"] = self.resolve_clausal_complement(child)

            # Rule 6: Fallback Noun-Compound Agent for Nominalizations (e.g., "Senate investigation")
            if tok.value in ("NOUN", "PROPN") and not event["agent"]:
                compound_mod = next((c for c in tok.children if c.dep == "compound"), None)
                if compound_mod:
                    event["agent"] = self.get_clean_np_span(compound_mod)

            # Rule 7: Universal High-Attachment Recovery Heuristic
            # Fixes parser attachment quirk where a trailing infinitival clause ('to be his chief of staff')
            # attaches to the matrix verb ('fuming') instead of the embedded nominal trigger ('elevation').
            if tok.value in ("NOUN", "PROPN") and not event["complement"]:
                # Also check if the parser attached the infinitive to the Patient NP inside 'of Stephen Miller'
                for child in tok.children:
                    if child.dep == "prep":
                        pobj = next((c for c in child.children if c.dep == "pobj"), None)
                        if pobj:
                            for grand_child in pobj.children:
                                if grand_child.dep in CLAUSAL_COMP_DEPS:
                                    recovered = self.resolve_clausal_complement(grand_child)
                                    if recovered:
                                        event["complement"] = recovered
                                        break

                # Check the governing matrix verb if still missing
                if (
                    not event["complement"]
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
                                event["complement"] = recovered
                                break

            # Keep events that have at least one extracted core argument
            if any([event["agent"], event["patient"], event["complement"]]):
                extracted_events.append(
                    Event(
                        trigger=event["trigger"],
                        type_=event["event_type"],
                        agent=event["agent"],
                        patient=event["patient"],
                        complement=event["complement"],
                    )
                )

        return extracted_events

    def get_clean_np_span(self, head_tok: TextAnnotation) -> TextAnnotation:
        """
        Extracts the clean noun phrase around `head_tok` (including determiners,
        compounds, possessors, and tight non-eventive 'of' modifiers like 'chief of staff')
        without pulling in nested event clauses or trailing prepositional chains.
        """
        for annotations in (
            head_tok.entities,
            head_tok.annotations_of_type(AnnotationTypes.PHRASE_CHUNK),
            head_tok.noun_chunks,
        ):
            if annotations:
                return annotations[0]

        included = {head_tok}
        queue = list(head_tok.children)

        while queue:
            child = queue.pop(0)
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
            source="event",
            type_=AnnotationTypes.ENTITY,
            value="MISC",
        )

    def resolve_clausal_complement(self, comp_tok: TextAnnotation) -> TextAnnotation | None:
        """
        Universally resolves an xcomp/acl/advcl complement:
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
                source="event",
                type_=AnnotationTypes.ENTITY,
                value="MISC",
            )
        return None
