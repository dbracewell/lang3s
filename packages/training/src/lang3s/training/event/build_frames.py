#!/usr/bin/env python3
"""
Generic Dependency-Based Event Extractor with Automated FrameNet & WordNet Lexicon Builder.

This script:
1. Automatically verifies/downloads required NLTK corpora (wordnet, omw-1.4, framenet_v17)
   and the spaCy English pipeline (en_core_web_sm).
2. Builds a generic EventFrame configuration and Trigger Lexicon by mining FrameNet
   frames/exemplars and expanding verb/noun triggers via WordNet synset seeds and
   morphological derivations (filtered to eventive noun senses like 'noun.act'/'noun.event').
3. Runs a universal dependency rule engine (handling active, passive, nominalized,
   compound, and high-attached infinitival complements) on test sentences.
"""

import re
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

# ==============================================================================
# 1. ENVIRONMENT & DATA BOOTSTRAPPING
# ==============================================================================


def ensure_dependencies_and_models() -> None:
    """
    Ensures NLTK corpora (WordNet, FrameNet) and spaCy's English model are downloaded.
    """
    print("[Setup] Checking NLTK corpora and spaCy language model...")
    try:
        import nltk
    except ImportError:
        print("[Setup] Installing nltk...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "nltk"])
        import nltk

    nltk_packages = [
        ("corpora/wordnet", "wordnet"),
        ("corpora/omw-1.4", "omw-1.4"),
        ("corpora/framenet_v17", "framenet_v17"),
    ]
    for resource_path, pkg_name in nltk_packages:
        try:
            nltk.data.find(resource_path)
        except LookupError:
            print(f"[Setup] Downloading NLTK package '{pkg_name}'...")
            nltk.download(pkg_name, quiet=True)

    try:
        import spacy
    except ImportError:
        print("[Setup] Installing spacy...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "spacy"])
        import spacy

    try:
        spacy.load("en_core_web_sm")
    except OSError:
        print("[Setup] Downloading spaCy model 'en_core_web_sm'...")
        subprocess.check_call([sys.executable, "-m", "spacy", "download", "en_core_web_sm"])

    print("[Setup] All dependencies and models are ready.\n")


# ==============================================================================
# 2. DATA STRUCTURES & FRAME CONFIGURATION
# ==============================================================================


@dataclass(frozen=True)
class EventFrame:
    """Represents a canonical event frame and its prepositional subcategorization."""

    event_type: str
    patient_preps: Set[str] = field(default_factory=lambda: {"of"})
    complement_preps: Set[str] = field(default_factory=set)

    def to_dict(self) -> dict:
        return {
            "event_type": self.event_type,
            "patient_preps": sorted(self.patient_preps),
            "complement_preps": sorted(self.complement_preps),
        }


# ==============================================================================
# 2B. UNIVERSAL FRAMENET SPEC GENERATOR (ALL ~1,220 FRAMENET FRAMES)
# ==============================================================================

# Universal archetypes of FrameNet Core Frame Element (FE) names.
# FrameNet reuses standard role names across its hierarchy; classifying them
# into Patient/Theme vs. Complement/Goal/Role allows automatic mapping of all frames.
UNIVERSAL_PATIENT_FE_KEYWORDS = {
    "theme",
    "patient",
    "undergoer",
    "item",
    "entity",
    "goods",
    "victim",
    "suspect",
    "accused",
    "arraignee",
    "stimulus",
    "topic",
    "evaluee",
    "incident",
    "phenomenon",
    "issue",
    "leader",
    "member",
    "employee",
    "content",
    "message",
    "text",
    "information",
    "created_entity",
    "offense",
}

UNIVERSAL_COMPLEMENT_FE_KEYWORDS = {
    "goal",
    "recipient",
    "role",
    "function",
    "result",
    "final_state",
    "Final_category",
    "source",
    "seller",
    "buyer",
    "charges",
    "purpose",
    "reason",
    "destination",
    "beneficiary",
    "instrument",
    "means",
    "value",
    "attribute",
    "new_leader",
    "old_leader",
    "co_participant",
    "addressee",
}

# Mapping from universal FE role types to the English prepositions that introduce them
FE_ROLE_TO_PATIENT_PREPS = {
    "stimulus": {"over", "at", "about", "with"},
    "topic": {"over", "about", "on", "into"},
    "suspect": {"of", "into", "against"},
    "accused": {"of", "against"},
    "incident": {"into", "over", "of"},
    "evaluee": {"of", "over", "against"},
}

FE_ROLE_TO_COMP_PREPS = {
    "goal": {"to", "into", "onto"},
    "recipient": {"to", "for"},
    "role": {"to", "as", "into"},
    "function": {"as", "to"},
    "source": {"from", "out"},
    "charges": {"for", "on", "with"},
    "purpose": {"for", "to"},
    "reason": {"for", "over", "because"},
    "beneficiary": {"for"},
    "instrument": {"with", "by", "through"},
}

# Optional high-value overrides & WordNet synset seeds for specific frames
CURATED_FRAME_OVERRIDES = {
    "Change_of_leadership": {
        "wordnet_synsets": ["elevate.v.01", "appoint.v.01", "nominate.v.01", "promote.v.02"],
        "default_patient_preps": {"of"},
        "default_comp_preps": {"to", "as", "into"},
    },
    "Emotion_directed": {
        "wordnet_synsets": ["fume.v.01", "protest.v.02", "denounce.v.01"],
        "default_patient_preps": {"over", "at", "about", "against"},
        "default_comp_preps": {"to", "with", "for"},
    },
}


def generate_all_framenet_specs(
    only_eventive_frames: bool = True,
    expand_wordnet_for_all: bool = False,
) -> Dict[str, dict]:
    """
    Dynamically generates FRAME_SPECS for the entire FrameNet corpus (~1,220 frames).

    How it works:
    1. Iterates through every frame in `nltk.corpus.framenet.frames()`.
    2. Filters to frames that contain at least one Verb (.v) or Eventive Noun (.n)
       Lexical Unit (skipping purely static attribute/color/measure frames if desired).
    3. Inspects each frame's Core Frame Elements (`f.FE`) to automatically assign
       `patient_fes`, `complement_fes`, `default_patient_preps`, and `default_comp_preps`.
    """
    from nltk.corpus import framenet as fn

    all_specs: Dict[str, dict] = {}

    for frame in fn.frames():
        fn_name = frame.name

        # Check if the frame has verbal or nominal lexical units
        has_verb_or_event_noun = any(
            lu_name.endswith(".v")
            or (lu_name.endswith(".n") and lu_name.rsplit(".", 1)[0].endswith(EVENTIVE_NOUN_SUFFIXES))
            for lu_name in frame.lexUnit.keys()
        )
        if only_eventive_frames and not has_verb_or_event_noun:
            continue

        patient_fes: Set[str] = set()
        complement_fes: Set[str] = set()
        patient_preps: Set[str] = {"of"}  # 'of' is universal for nominalized objects
        comp_preps: Set[str] = {"to", "for", "with", "as"}

        # Inspect Core and Core-Unexpressed Frame Elements in this FrameNet frame
        for fe_name, fe_obj in frame.FE.items():
            if fe_obj.coreType not in ("Core", "Core-Unexpressed", "Peripheral"):
                continue

            fe_lower = fe_name.lower()

            # Match against universal Patient/Theme vs. Complement/Role archetypes
            if any(k in fe_lower for k in UNIVERSAL_PATIENT_FE_KEYWORDS):
                patient_fes.add(fe_name)
                for key, preps in FE_ROLE_TO_PATIENT_PREPS.items():
                    if key in fe_lower:
                        patient_preps.update(preps)

            if any(k in fe_lower for k in UNIVERSAL_COMPLEMENT_FE_KEYWORDS):
                complement_fes.add(fe_name)
                for key, preps in FE_ROLE_TO_COMP_PREPS.items():
                    if key in fe_lower:
                        comp_preps.update(preps)

        # Merge any curated WordNet seeds or preposition overrides
        override = CURATED_FRAME_OVERRIDES.get(fn_name, {})
        patient_preps.update(override.get("default_patient_preps", set()))
        comp_preps.update(override.get("default_comp_preps", set()))

        all_specs[fn_name.upper()] = {
            "framenet_frames": [fn_name],
            "wordnet_synsets": override.get("wordnet_synsets", []),
            "patient_fes": patient_fes,
            "complement_fes": complement_fes,
            "default_patient_preps": patient_preps,
            "default_comp_preps": comp_preps,
            "expand_wordnet": expand_wordnet_for_all or (fn_name in CURATED_FRAME_OVERRIDES),
        }

    return all_specs


# WordNet lexicographer file names (lexnames) that denote eventive or state nouns
# rather than concrete objects or human agents (e.g. filters out 'elevator' while keeping 'elevation').
EVENTIVE_NOUN_LEXNAMES = {
    "noun.act",
    "noun.event",
    "noun.process",
    "noun.state",
    "noun.communication",
    "noun.feeling",
    "noun.cognition",
    "noun.phenomenon",
}

EVENTIVE_NOUN_SUFFIXES = (
    "tion",
    "sion",
    "ment",
    "ance",
    "ence",
    "al",
    "ure",
    "ing",
    "age",
    "y",
    "sis",
    "suit",
    "probe",
)


# ==============================================================================
# 3. AUTOMATED FRAMENET + WORDNET LEXICON BUILDER
# ==============================================================================


def expand_derivations_with_wordnet(lemma_str: str, pos_tag: str) -> Set[str]:
    """
    Given a base verb or noun lemma, traverses WordNet's derivationally_related_forms()
    to collect both the verbal base and its eventive nominalizations.
    """
    from nltk.corpus import wordnet as wn

    expanded = {lemma_str.lower()}
    wn_pos = wn.VERB if pos_tag.upper().startswith("V") else wn.NOUN

    try:
        synsets = wn.synsets(lemma_str, pos=wn_pos)
    except Exception:
        return expanded

    for syn in synsets:
        # For nouns, only expand from eventive/action synsets
        if wn_pos == wn.NOUN and syn.lexname() not in EVENTIVE_NOUN_LEXNAMES:
            continue

        for lemma_obj in syn.lemmas():
            if lemma_obj.name().lower() != lemma_str.lower():
                continue
            for derived in lemma_obj.derivationally_related_forms():
                d_name = derived.name().lower()
                if "_" in d_name or "-" in d_name:
                    continue
                d_syn = derived.synset()
                if d_syn.pos() == "v":
                    expanded.add(d_name)
                elif d_syn.pos() == "n" and (
                    d_syn.lexname() in EVENTIVE_NOUN_LEXNAMES and d_name.endswith(EVENTIVE_NOUN_SUFFIXES)
                ):
                    expanded.add(d_name)

    return expanded


def expand_from_synset_seeds(synset_ids: List[str]) -> Set[str]:
    """
    Extracts all single-word lemmas from specified WordNet synsets and follows
    their derivational links to eventive nouns and verbs.
    """
    from nltk.corpus import wordnet as wn

    triggers: Set[str] = set()
    for syn_id in synset_ids:
        try:
            syn = wn.synset(syn_id)
        except Exception:
            continue

        for lemma in syn.lemmas():
            l_text = lemma.name().lower()
            if "_" not in l_text and "-" not in l_text:
                triggers.add(l_text)

            for derived in lemma.derivationally_related_forms():
                d_syn = derived.synset()
                d_text = derived.name().lower()
                if "_" not in d_text and "-" not in d_text:
                    if d_syn.pos() == "v" or (
                        d_syn.pos() == "n"
                        and d_syn.lexname() in EVENTIVE_NOUN_LEXNAMES
                        and d_text.endswith(EVENTIVE_NOUN_SUFFIXES)
                    ):
                        triggers.add(d_text)

    return triggers


def build_framenet_wordnet_lexicon(
    use_all_framenet: bool = True,
    expand_wordnet_for_all: bool = False,
) -> Tuple[Dict[str, EventFrame], Dict[str, EventFrame]]:
    """
    Builds the EventFrame dictionary and Trigger Lemma -> EventFrame lexicon
    across all FrameNet frames (or a custom spec dict) + WordNet synset seeds.

    Args:
        use_all_framenet: If True, dynamically generates specs for all ~1,220 FrameNet frames.
        expand_wordnet_for_all: If True, runs WordNet derivational expansion on all ~13,000
                                FrameNet LUs (takes ~5-8 seconds). If False, expands FrameNet
                                LUs directly and runs WordNet expansion on curated frames.
    """
    from nltk.corpus import framenet as fn

    specs_to_build = generate_all_framenet_specs(
        only_eventive_frames=True,
        expand_wordnet_for_all=expand_wordnet_for_all,
    )

    frames: Dict[str, EventFrame] = {}
    trigger_lexicon: Dict[str, EventFrame] = {}
    priority_triggers: Set[str] = set()

    for event_type, spec in specs_to_build.items():
        patient_preps = set(spec["default_patient_preps"])
        comp_preps = set(spec["default_comp_preps"])
        discovered_triggers: Set[str] = set()

        # 1. Harvest Lexical Units from FrameNet frames
        for fn_frame_name in spec.get("framenet_frames", []):
            try:
                fn_frame = fn.frame_by_name(fn_frame_name)
            except Exception:
                continue

            for lu_name in fn_frame.lexUnit.keys():
                if "." not in lu_name:
                    continue
                base_lemma, pos_tag = lu_name.rsplit(".", 1)
                base_lemma = base_lemma.strip().lower()
                pos_tag = pos_tag.strip().upper()

                # Keep single-word verbs and nouns
                if pos_tag not in ("V", "N") or " " in base_lemma or "-" in base_lemma:
                    continue

                if pos_tag == "N" and not base_lemma.endswith(EVENTIVE_NOUN_SUFFIXES):
                    continue

                discovered_triggers.add(base_lemma)
                if spec.get("expand_wordnet", False):
                    discovered_triggers.update(expand_derivations_with_wordnet(base_lemma, pos_tag))

        # 2. Harvest high-precision WordNet synset seeds and their nominalizations
        seed_triggers = expand_from_synset_seeds(spec.get("wordnet_synsets", []))
        discovered_triggers.update(seed_triggers)

        if not discovered_triggers:
            continue

        # Create the immutable EventFrame instance
        frame_obj = EventFrame(
            event_type=event_type,
            patient_preps=patient_preps,
            complement_preps=comp_preps,
        )
        frames[event_type] = frame_obj

        # Register triggers (Explicit seed lemmas take priority when polysemous)
        for trig in sorted(discovered_triggers):
            if trig in seed_triggers:
                trigger_lexicon[trig] = frame_obj
                priority_triggers.add(trig)
            elif trig not in priority_triggers and trig not in trigger_lexicon:
                trigger_lexicon[trig] = frame_obj

    return frames, trigger_lexicon


# ==============================================================================
# 4. UNIVERSAL DEPENDENCY EVENT EXTRACTOR
# ==============================================================================

# Universal Dependency & ClearNLP Role Sets
AGENT_DEPS = {"nsubj", "poss", "nmod:poss", "csubj"}
PATIENT_DEPS = {"dobj", "obj", "nsubjpass", "nsubj:pass", "dative"}
CLAUSAL_COMP_DEPS = {"xcomp", "advcl", "acl", "relcl", "oprd"}
PREDICATE_ATTR_DEPS = {"attr", "acomp", "oprd"}

# Boundaries where a clean argument NP span should stop expanding
CLAUSE_BOUNDARY_DEPS = {"prep", "acl", "relcl", "advcl", "xcomp", "ccomp", "rcmod", "punct", "appos"}


def get_clean_np_span(head_tok, trigger_lexicon: Dict[str, EventFrame]) -> str:
    """
    Extracts the clean noun phrase around `head_tok` (including determiners,
    compounds, possessors, and tight non-eventive 'of' modifiers like 'chief of staff')
    without pulling in nested event clauses or trailing prepositional chains.
    """
    included = {head_tok}
    queue = list(head_tok.children)

    while queue:
        child = queue.pop(0)
        # Allow tightly bound 'of' post-modifiers (e.g., "his chief of staff")
        # only when `head_tok` is NOT itself an event trigger.
        if child.dep_ == "prep" and child.lemma_.lower() == "of":
            if head_tok.lemma_.lower() not in trigger_lexicon:
                included.add(child)
                queue.extend(child.children)
            continue

        # Exclude possessive children if the head itself is an event nominalization
        # so "Trump's elevation" as a patient of "fuming" still reads cleanly,
        # or keep possessors for standard entity NPs ("his chief").
        if child.dep_ not in CLAUSE_BOUNDARY_DEPS:
            included.add(child)
            queue.extend(child.children)

    ordered = sorted(included, key=lambda t: t.i)
    # Clean up spacing around possessive clitics ('s / ’s)
    raw_span = " ".join(t.text for t in ordered)
    return re.sub(r"\s+(['’]s\b)", r"\1", raw_span)


def resolve_clausal_complement(comp_tok, trigger_lexicon: Dict[str, EventFrame]) -> Optional[str]:
    """
    Universally resolves an xcomp/acl/advcl complement:
    - If copular ('to be his chief of staff'), extracts the predicative attribute ('his chief of staff').
    - If a lexical action verb ('to resign immediately'), extracts the non-punct subtree.
    """
    if comp_tok.lemma_.lower() in ("be", "become", "remain"):
        for child in comp_tok.children:
            if child.dep_ in PREDICATE_ATTR_DEPS:
                return get_clean_np_span(child, trigger_lexicon)
            if child.dep_ == "prep":
                pobj = next((c for c in child.children if c.dep_ == "pobj"), None)
                if pobj:
                    return get_clean_np_span(pobj, trigger_lexicon)
    else:
        sub_tokens = [t for t in comp_tok.subtree if t.dep_ != "punct"]
        return " ".join(t.text for t in sub_tokens)
    return None


def extract_events_from_doc(doc, trigger_lexicon: Dict[str, EventFrame]) -> List[Dict[str, Optional[str]]]:
    """
    Runs the universal dependency rule engine over a parsed spaCy Doc.
    Handles active verbs, passive verbs, nominalizations, compounds, and
    the high-attachment recovery heuristic for trailing infinitival clauses.
    """
    extracted_events = []

    for tok in doc:
        # Only consider verbs and nouns/proper-nouns as potential event triggers
        if tok.pos_ not in ("VERB", "NOUN", "PROPN"):
            continue

        lemma = tok.lemma_.lower()
        frame = trigger_lexicon.get(lemma)
        if not frame:
            continue

        event = {
            "trigger": tok.text,
            "lemma": lemma,
            "pos": tok.pos_,
            "event_type": frame.event_type,
            "agent": None,
            "patient": None,
            "complement": None,
        }

        for child in tok.children:
            dep = child.dep_
            child_lemma = child.lemma_.lower()

            # Rule 1: Universal Agent (Active subject or Nominal Possessor)
            if dep in AGENT_DEPS and not event["agent"]:
                event["agent"] = get_clean_np_span(child, trigger_lexicon)

            # Rule 2: Prepositional Agent ("by X" in passives or nominalizations)
            elif dep in ("agent", "prep") and child_lemma == "by" and not event["agent"]:
                pobj = next((c for c in child.children if c.dep_ == "pobj"), None)
                if pobj:
                    event["agent"] = get_clean_np_span(pobj, trigger_lexicon)

            # Rule 3: Universal Patient (Direct object or Passive subject)
            elif dep in PATIENT_DEPS and not event["patient"]:
                event["patient"] = get_clean_np_span(child, trigger_lexicon)

            # Rule 4: Frame-Driven Prepositional Arguments (Patient vs. Complement/Role)
            elif dep == "prep":
                pobj = next((c for c in child.children if c.dep_ == "pobj"), None)
                if not pobj:
                    continue
                if child_lemma in frame.patient_preps and not event["patient"]:
                    event["patient"] = get_clean_np_span(pobj, trigger_lexicon)
                elif child_lemma in frame.complement_preps and not event["complement"]:
                    event["complement"] = get_clean_np_span(pobj, trigger_lexicon)

            # Rule 5: Universal Clausal / Predicative Complement (xcomp, acl, advcl, oprd)
            elif dep in CLAUSAL_COMP_DEPS and not event["complement"]:
                event["complement"] = resolve_clausal_complement(child, trigger_lexicon)

        # Rule 6: Fallback Noun-Compound Agent for Nominalizations (e.g., "Senate investigation")
        if tok.pos_ in ("NOUN", "PROPN") and not event["agent"]:
            compound_mod = next((c for c in tok.children if c.dep_ == "compound"), None)
            if compound_mod:
                event["agent"] = get_clean_np_span(compound_mod, trigger_lexicon)

        # Rule 7: Universal High-Attachment Recovery Heuristic
        # Fixes parser attachment quirk where a trailing infinitival clause ('to be his chief of staff')
        # attaches to the matrix verb ('fuming') instead of the embedded nominal trigger ('elevation').
        if tok.pos_ in ("NOUN", "PROPN") and not event["complement"]:
            # Also check if the parser attached the infinitive to the Patient NP inside 'of Stephen Miller'
            for child in tok.children:
                if child.dep_ == "prep":
                    pobj = next((c for c in child.children if c.dep_ == "pobj"), None)
                    if pobj:
                        for grand_child in pobj.children:
                            if grand_child.dep_ in CLAUSAL_COMP_DEPS:
                                recovered = resolve_clausal_complement(grand_child, trigger_lexicon)
                                if recovered:
                                    event["complement"] = recovered
                                    break

            # Check the governing matrix verb if still missing
            if not event["complement"] and tok.head.dep_ == "prep" and tok.head.head.pos_ == "VERB":
                matrix_verb = tok.head.head
                for sibling in matrix_verb.children:
                    if sibling.dep_ in CLAUSAL_COMP_DEPS and sibling.i > tok.i:
                        recovered = resolve_clausal_complement(sibling, trigger_lexicon)
                        if recovered:
                            event["complement"] = recovered
                            break

        # Keep events that have at least one extracted core argument
        if any([event["agent"], event["patient"], event["complement"]]):
            extracted_events.append(event)

    return extracted_events


# ==============================================================================
# 5. MAIN EXECUTION & DEMONSTRATION
# ==============================================================================


def main() -> None:
    """Build the FrameNet and WordNet event lexicon."""
    ensure_dependencies_and_models()
    print("[Lexicon] Generating FRAME_SPECS for all eventive FrameNet frames & WordNet...")
    frames, trigger_lexicon = build_framenet_wordnet_lexicon(
        use_all_framenet=True,
        expand_wordnet_for_all=True,
    )
    print(f"[Lexicon] Built {len(frames)} EventFrames and {len(trigger_lexicon)} unique trigger lemmas.\n")


if __name__ == "__main__":
    main()
