"""Hobbs' (1978) syntax-based pronoun coreference resolution algorithm.

Traverses synthesized constituent parse trees for each sentence in a Document,
applying breadth-first left-to-right search combined with morphological agreement
(gender, number, person, animacy), Chomskyan binding constraints (reflexives vs.
pronouns), grammatical role salience ranking, and inter-sentential recency.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from lang3s.nlp.language import get_language
from lang3s.nlp.ontology import Ontology, get_ontology
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, TextAnnotation, format_source
from lang3s.nlp.utils.constituent_tree import (
    ConstituentNode,
    build_constituent_tree,
    get_grammatical_role,
)

from ..versioning import package_version
from ._direct_speech import find_speech_contexts
from ._helper import NO_COREF_ONTOLOGY_TYPES, should_perform_coref
from ._quotes import NON_COREF_ENT_TYPES, AttributedQuote, QuoteMap, find_quote_spans

# Grammatical role salience ranking (lower index = higher priority/salience)
GRAMMATICAL_ROLE_PRIORITY: dict[str, int] = {
    "subject": 0,
    "object": 1,
    "indirect_object": 2,
    "attribute": 2,
    "prepositional_object": 3,
    "possessor": 4,
    "appositive": 4,
    "other": 5,
}


# First-person singular pronouns that refer to the speaker of an attributed quote
FIRST_PERSON_SINGULAR = frozenset({"i", "me", "my", "mine", "myself"})
# Second-person singular pronouns that refer to the addressee of an attributed quote
SECOND_PERSON_SINGULAR = frozenset({"you", "your", "yours", "yourself"})
# Dependents that mark a token as a modified noun (e.g. "the coal mine") rather than a pronoun
NOMINAL_MODIFIER_RELATIONS = frozenset({"det", "compound", "amod", "nummod", "poss"})

WEATHER_VERBS = frozenset({"rain", "snow", "hail", "thunder", "pour", "drizzle", "sleet", "freeze", "storm"})
RAISING_VERBS = frozenset({"seem", "appear", "happen", "turn"})

# English pronoun feature tables for fallback & enriched agreement
PRONOUN_FEATURES: dict[str, dict[str, Any]] = {
    # 3rd person singular masculine
    "he": {"gender": {"Masc"}, "number": "Sing", "person": "3", "animacy": "animate", "reflex": False, "poss": False},
    "him": {"gender": {"Masc"}, "number": "Sing", "person": "3", "animacy": "animate", "reflex": False, "poss": False},
    "his": {"gender": {"Masc"}, "number": "Sing", "person": "3", "animacy": "animate", "reflex": False, "poss": True},
    "himself": {
        "gender": {"Masc"},
        "number": "Sing",
        "person": "3",
        "animacy": "animate",
        "reflex": True,
        "poss": False,
    },
    # 3rd person singular feminine
    "she": {"gender": {"Fem"}, "number": "Sing", "person": "3", "animacy": "animate", "reflex": False, "poss": False},
    "her": {"gender": {"Fem"}, "number": "Sing", "person": "3", "animacy": "animate", "reflex": False, "poss": None},
    "hers": {"gender": {"Fem"}, "number": "Sing", "person": "3", "animacy": "animate", "reflex": False, "poss": True},
    "herself": {
        "gender": {"Fem"},
        "number": "Sing",
        "person": "3",
        "animacy": "animate",
        "reflex": True,
        "poss": False,
    },
    # 3rd person singular neuter
    "it": {
        "gender": {"Neut"},
        "number": "Sing",
        "person": "3",
        "animacy": "inanimate",
        "reflex": False,
        "poss": False,
    },
    "its": {
        "gender": {"Neut"},
        "number": "Sing",
        "person": "3",
        "animacy": "inanimate",
        "reflex": False,
        "poss": True,
    },
    "itself": {
        "gender": {"Neut"},
        "number": "Sing",
        "person": "3",
        "animacy": "inanimate",
        "reflex": True,
        "poss": False,
    },
    # 3rd person plural
    "they": {
        "gender": {"Masc", "Fem", "Neut"},
        "number": "Plur",
        "person": "3",
        "animacy": "any",
        "reflex": False,
        "poss": False,
    },
    "them": {
        "gender": {"Masc", "Fem", "Neut"},
        "number": "Plur",
        "person": "3",
        "animacy": "any",
        "reflex": False,
        "poss": False,
    },
    "their": {
        "gender": {"Masc", "Fem", "Neut"},
        "number": "Plur",
        "person": "3",
        "animacy": "any",
        "reflex": False,
        "poss": True,
    },
    "theirs": {
        "gender": {"Masc", "Fem", "Neut"},
        "number": "Plur",
        "person": "3",
        "animacy": "any",
        "reflex": False,
        "poss": True,
    },
    "themselves": {
        "gender": {"Masc", "Fem", "Neut"},
        "number": "Plur",
        "person": "3",
        "animacy": "any",
        "reflex": True,
        "poss": False,
    },
    "themself": {
        "gender": {"Masc", "Fem"},
        "number": "Sing",
        "person": "3",
        "animacy": "animate",
        "reflex": True,
        "poss": False,
    },
    # 1st person
    "i": {
        "gender": {"Masc", "Fem"},
        "number": "Sing",
        "person": "1",
        "animacy": "animate",
        "reflex": False,
        "poss": False,
    },
    "me": {
        "gender": {"Masc", "Fem"},
        "number": "Sing",
        "person": "1",
        "animacy": "animate",
        "reflex": False,
        "poss": False,
    },
    "my": {
        "gender": {"Masc", "Fem"},
        "number": "Sing",
        "person": "1",
        "animacy": "animate",
        "reflex": False,
        "poss": True,
    },
    "mine": {
        "gender": {"Masc", "Fem"},
        "number": "Sing",
        "person": "1",
        "animacy": "animate",
        "reflex": False,
        "poss": True,
    },
    "myself": {
        "gender": {"Masc", "Fem"},
        "number": "Sing",
        "person": "1",
        "animacy": "animate",
        "reflex": True,
        "poss": False,
    },
    "we": {
        "gender": {"Masc", "Fem"},
        "number": "Plur",
        "person": "1",
        "animacy": "animate",
        "reflex": False,
        "poss": False,
    },
    "us": {
        "gender": {"Masc", "Fem"},
        "number": "Plur",
        "person": "1",
        "animacy": "animate",
        "reflex": False,
        "poss": False,
    },
    "our": {
        "gender": {"Masc", "Fem"},
        "number": "Plur",
        "person": "1",
        "animacy": "animate",
        "reflex": False,
        "poss": True,
    },
    "ours": {
        "gender": {"Masc", "Fem"},
        "number": "Plur",
        "person": "1",
        "animacy": "animate",
        "reflex": False,
        "poss": True,
    },
    "ourselves": {
        "gender": {"Masc", "Fem"},
        "number": "Plur",
        "person": "1",
        "animacy": "animate",
        "reflex": True,
        "poss": False,
    },
    # 2nd person
    "you": {
        "gender": {"Masc", "Fem"},
        "number": "Sing",
        "person": "2",
        "animacy": "animate",
        "reflex": False,
        "poss": False,
    },
    "your": {
        "gender": {"Masc", "Fem"},
        "number": "Sing",
        "person": "2",
        "animacy": "animate",
        "reflex": False,
        "poss": True,
    },
    "yours": {
        "gender": {"Masc", "Fem"},
        "number": "Sing",
        "person": "2",
        "animacy": "animate",
        "reflex": False,
        "poss": True,
    },
    "yourself": {
        "gender": {"Masc", "Fem"},
        "number": "Sing",
        "person": "2",
        "animacy": "animate",
        "reflex": True,
        "poss": False,
    },
    "yourselves": {
        "gender": {"Masc", "Fem"},
        "number": "Plur",
        "person": "2",
        "animacy": "animate",
        "reflex": True,
        "poss": False,
    },
    # Relative pronouns (human)
    "who": {
        "gender": {"Masc", "Fem"},
        "number": "any",
        "person": "3",
        "animacy": "animate",
        "reflex": False,
        "poss": False,
    },
    "whom": {
        "gender": {"Masc", "Fem"},
        "number": "any",
        "person": "3",
        "animacy": "animate",
        "reflex": False,
        "poss": False,
    },
    "whose": {
        "gender": {"Masc", "Fem", "Neut"},
        "number": "any",
        "person": "3",
        "animacy": "any",
        "reflex": False,
        "poss": True,
    },
}

MASCULINE_WORDS = frozenset(
    {
        # nouns & titles
        "man",
        "men",
        "boy",
        "boys",
        "father",
        "dad",
        "brother",
        "son",
        "uncle",
        "nephew",
        "husband",
        "grandfather",
        "grandson",
        "boyfriend",
        "groom",
        "widower",
        "gentleman",
        "gentlemen",
        "guy",
        "fellow",
        "king",
        "prince",
        "duke",
        "earl",
        "count",
        "baron",
        "lord",
        "emperor",
        "tsar",
        "sultan",
        "sheikh",
        "monk",
        "priest",
        "pope",
        "actor",
        "waiter",
        "businessman",
        "congressman",
        "spokesman",
        "policeman",
        "fireman",
        "chairman",
        "stuntman",
        "patrolman",
        "airman",
        "seaman",
        "mr",
        "mr.",
        "sir",
        "fr",
        "fr.",
        "sr",
        "sr.",
        "jr",
        "jr.",
        # common masculine given names
        "john",
        "william",
        "james",
        "charles",
        "george",
        "frank",
        "joseph",
        "thomas",
        "henry",
        "robert",
        "edward",
        "harry",
        "walter",
        "arthur",
        "fred",
        "albert",
        "samuel",
        "david",
        "louis",
        "joe",
        "charlie",
        "clarence",
        "richard",
        "andrew",
        "daniel",
        "ernest",
        "will",
        "jesse",
        "oscar",
        "lewis",
        "peter",
        "benjamin",
        "frederick",
        "willie",
        "alfred",
        "sam",
        "roy",
        "herbert",
        "jacob",
        "tom",
        "elmer",
        "carl",
        "lee",
        "howard",
        "martin",
        "michael",
        "bert",
        "herman",
        "jim",
        "francis",
        "harvey",
        "eugene",
        "ralph",
        "ed",
        "claude",
        "edwin",
        "ben",
        "charley",
        "paul",
        "edgar",
        "isaac",
        "otto",
        "luther",
        "lawrence",
        "ira",
        "patrick",
        "oliver",
        "theodore",
        "hugh",
        "clyde",
        "alexander",
        "august",
        "floyd",
        "homer",
        "jack",
        "leonard",
        "horace",
        "marion",
        "philip",
        "allen",
        "archie",
        "stephen",
        "chester",
        "willis",
        "raymond",
        "rufus",
        "warren",
        "lloyd",
        "milton",
        "alex",
        "bernard",
        "dan",
        "julius",
        "sidney",
        "alvin",
        "bill",
        "bob",
        "bobby",
        "brian",
        "bruce",
        "chris",
        "christopher",
        "craig",
        "dennis",
        "donald",
        "douglas",
        "eric",
        "gary",
        "greg",
        "gregory",
        "jason",
        "jeff",
        "jeffrey",
        "jeremy",
        "jerry",
        "jon",
        "jonathan",
        "josh",
        "joshua",
        "justin",
        "keith",
        "ken",
        "kenneth",
        "kevin",
        "kyle",
        "larry",
        "luke",
        "mark",
        "matt",
        "matthew",
        "mike",
        "nathan",
        "nick",
        "nicholas",
        "randy",
        "roger",
        "ron",
        "ronald",
        "russell",
        "ryan",
        "scott",
        "sean",
        "steve",
        "steven",
        "terry",
        "tim",
        "timothy",
        "todd",
        "tony",
        "anthony",
        "tyler",
        "victor",
        "vincent",
        "wayne",
        "zachary",
        "eliot",
        "spitzer",
        "adam",
        "aaron",
        "alan",
        "austin",
        "brandon",
        "bryan",
        "christian",
        "dylan",
        "elijah",
        "ethan",
        "gabriel",
        "harold",
        "jordan",
        "jose",
        "juan",
        "logan",
        "mason",
        "noah",
    }
)

FEMININE_WORDS = frozenset(
    {
        # nouns & titles
        "woman",
        "women",
        "girl",
        "girls",
        "mother",
        "mom",
        "sister",
        "daughter",
        "aunt",
        "niece",
        "wife",
        "wives",
        "grandmother",
        "granddaughter",
        "girlfriend",
        "bride",
        "widow",
        "lady",
        "ladies",
        "madam",
        "queen",
        "princess",
        "duchess",
        "countess",
        "baroness",
        "empress",
        "nun",
        "actress",
        "waitress",
        "businesswoman",
        "congresswoman",
        "spokeswoman",
        "policewoman",
        "chairwoman",
        "mrs",
        "mrs.",
        "ms",
        "ms.",
        "miss",
        # common feminine given names
        "mary",
        "anna",
        "emma",
        "elizabeth",
        "minnie",
        "margaret",
        "ida",
        "alice",
        "bertha",
        "sarah",
        "annie",
        "clara",
        "ella",
        "florence",
        "cora",
        "martha",
        "laura",
        "nellie",
        "grace",
        "carrie",
        "maude",
        "mabel",
        "bessie",
        "jennie",
        "gertrude",
        "julia",
        "hattie",
        "edith",
        "mattie",
        "rose",
        "catherine",
        "lillian",
        "ada",
        "lillie",
        "helen",
        "jessie",
        "louise",
        "ethel",
        "lula",
        "myrtle",
        "eva",
        "frances",
        "lena",
        "lucy",
        "edna",
        "maggie",
        "pearl",
        "daisy",
        "fannie",
        "josephine",
        "dora",
        "rosa",
        "katherine",
        "agnes",
        "marie",
        "nora",
        "may",
        "mamie",
        "blanche",
        "stella",
        "ellen",
        "nancy",
        "effie",
        "sallie",
        "nettie",
        "della",
        "lizzie",
        "flora",
        "susie",
        "maud",
        "mae",
        "etta",
        "harriet",
        "sadie",
        "caroline",
        "katie",
        "lydia",
        "elsie",
        "kate",
        "susan",
        "mollie",
        "alma",
        "addie",
        "georgia",
        "eliza",
        "lulu",
        "nannie",
        "lottie",
        "amanda",
        "belle",
        "charlotte",
        "rebecca",
        "ruth",
        "viola",
        "olive",
        "amelia",
        "hannah",
        "jane",
        "virginia",
        "emily",
        "matilda",
        "irene",
        "kathryn",
        "esther",
        "henrietta",
        "ona",
        "amy",
        "rachel",
        "sara",
        "sally",
        "anne",
        "wendy",
        "patricia",
        "jennifer",
        "linda",
        "barbara",
        "jessica",
        "karen",
        "lisa",
        "betty",
        "sandra",
        "ashley",
        "kimberly",
        "donna",
        "michelle",
        "carol",
        "dorothy",
        "melissa",
        "deborah",
        "stephanie",
        "sharon",
        "cynthia",
        "kathleen",
        "angela",
        "shirley",
        "brenda",
        "pamela",
        "nicole",
        "samantha",
        "christine",
        "debra",
        "carolyn",
        "janet",
        "maria",
        "heather",
        "diane",
        "julie",
        "olivia",
        "joyce",
        "victoria",
        "kelly",
        "lauren",
        "christina",
        "joan",
        "evelyn",
        "judith",
        "megan",
        "andrea",
        "cheryl",
        "jacqueline",
        "gloria",
        "teresa",
        "ann",
        "madison",
        "janice",
        "jean",
        "abigail",
        "judy",
        "sophia",
        "denise",
        "amber",
        "doris",
        "marilyn",
        "danielle",
        "beverly",
        "isabella",
        "theresa",
        "diana",
        "natalie",
        "brittany",
        "kayla",
        "alexis",
        "lori",
        "claire",
        "chloe",
        "lily",
        "zoey",
    }
)

ANIMATE_NEUTRAL_WORDS = frozenset(
    {
        "person",
        "people",
        "child",
        "children",
        "kid",
        "kids",
        "baby",
        "babies",
        "infant",
        "teenager",
        "adult",
        "human",
        "individual",
        "friend",
        "neighbor",
        "neighbour",
        "parent",
        "sibling",
        "cousin",
        "spouse",
        "partner",
        "colleague",
        "coworker",
        "classmate",
        "roommate",
        "teammate",
        "student",
        "pupil",
        "worker",
        "employee",
        "employer",
        "boss",
        "leader",
        "member",
        "citizen",
        "resident",
        "customer",
        "client",
        "patient",
        "guest",
        "visitor",
        "passenger",
        "traveler",
        "traveller",
        "pedestrian",
        "witness",
        "victim",
        "suspect",
        "criminal",
        "thief",
        "prisoner",
        "soldier",
        "warrior",
        "hero",
        "villain",
        "stranger",
        "foreigner",
        "tourist",
        "voter",
        "fan",
        "supporter",
        "opponent",
        "rival",
        "enemy",
        "ally",
        "owner",
        "buyer",
        "seller",
        "user",
        "caller",
        "speaker",
        "listener",
        "reader",
        "viewer",
        "winner",
        "loser",
        "candidate",
        "nominee",
        "applicant",
        "participant",
        "volunteer",
        "someone",
        "somebody",
        "anyone",
        "anybody",
        "everyone",
        "everybody",
        "nobody",
        "noone",
    }
)


@dataclass
class MentionFeatures:
    """Linguistic and morphological features for an NP or pronoun mention."""

    gender: set[str] = field(default_factory=lambda: {"Masc", "Fem", "Neut"})
    number: str = "Sing"  # "Sing", "Plur", or "any"
    person: str = "3"  # "1", "2", "3"
    animacy: str = "any"  # "animate", "inanimate", "collective", "non_coref", "any"
    is_pronoun: bool = False
    is_reflexive: bool = False
    is_possessive: bool = False
    is_relative: bool = False
    is_pleonastic: bool = False
    entity_type: str = ""
    grammatical_role: str = "other"


@dataclass
class HobbsCandidate:
    """A candidate antecedent proposed by Hobbs' algorithm."""

    node: ConstituentNode
    sentence_distance: int
    hobbs_distance: int
    tree_depth: int
    grammatical_role: str


def _is_pleonastic_it(token: TextAnnotation, sent_tokens: list[TextAnnotation]) -> bool:
    """Detect non-referential (expletive/pleonastic) uses of 'it'."""
    if token.content.lower() != "it":
        return False
    dep = token.get(Metadata.RELATION, "")
    if dep == "expl":
        return True
    if dep not in ("nsubj", "nsubjpass"):
        return False
    head_idx = token.get(Metadata.HEAD)
    if head_idx is None or head_idx == token.start:
        return False
    doc_tokens = token.owner.tokens
    if not (0 <= head_idx < len(doc_tokens)):
        return False
    head_tok = doc_tokens[head_idx]
    head_lemma = head_tok.lemma.lower()
    if head_lemma in WEATHER_VERBS:
        return True
    head_children = [t for t in sent_tokens if t.get(Metadata.HEAD) == head_tok.start and t.start != head_tok.start]
    if head_lemma in RAISING_VERBS:
        if any(c.get(Metadata.RELATION) in ("ccomp", "xcomp") for c in head_children):
            return True
    if head_lemma in ("be", "is", "was", "seem", "appear"):
        has_acomp = any(c.get(Metadata.RELATION) == "acomp" for c in head_children)
        has_clausal = any(
            c.get(Metadata.RELATION) in ("ccomp", "xcomp", "advcl")
            or any(
                gc.get(Metadata.RELATION) in ("ccomp", "xcomp")
                for gc in sent_tokens
                if gc.get(Metadata.HEAD) == c.start and gc.start != c.start
            )
            for c in head_children
        )
        if has_acomp and has_clausal:
            return True
    return False


def extract_mention_features(
    node: ConstituentNode,
    language_code: str = "en",
) -> MentionFeatures:
    """Extract gender, number, person, animacy, and binding properties for an NP node."""
    if node.features is not None:
        return node.features

    language = get_language(language_code)
    head = node.head_token
    if head is None:
        feats = MentionFeatures(grammatical_role=node.grammatical_role)
        node.features = feats
        return feats

    doc_text = head.owner
    span_tokens = doc_text.tokens[node.start : node.end]
    dep = head.get(Metadata.RELATION, "")
    role = node.grammatical_role if node.grammatical_role != "other" else get_grammatical_role(dep)

    # Coordinated NP (e.g., "John and Mary")
    if node.is_coordinated:
        feats = MentionFeatures(
            gender={"Masc", "Fem", "Neut"},
            number="Plur",
            person="3",
            animacy="any",
            is_pronoun=False,
            grammatical_role=role,
            entity_type="Person",
        )
        child_nps = [c for c in node.children if c.label == "NP"]
        if child_nps:
            child_feats = [extract_mention_features(c, language_code) for c in child_nps]
            if all(cf.animacy == "animate" for cf in child_feats):
                feats.animacy = "animate"
                feats.entity_type = "Person"
            elif all(cf.animacy == "inanimate" for cf in child_feats):
                feats.animacy = "inanimate"
                feats.entity_type = child_feats[0].entity_type
        node.features = feats
        return feats

    word_lower = head.content.lower()
    tag = head.get(Metadata.TAG, "")
    pos = head.value
    pron_type = head.get(Metadata.PRON_TYPE, "")

    is_single_token = (node.end - node.start) == 1
    is_pron = is_single_token and (
        pos == "PRON" or tag in ("PRP", "PRP$", "WP", "WP$") or word_lower in PRONOUN_FEATURES
    )

    if is_pron and word_lower in PRONOUN_FEATURES:
        p_info = PRONOUN_FEATURES[word_lower]
        gender = set(p_info["gender"])
        if head.get(Metadata.GENDER):
            gender = {head[Metadata.GENDER]}  # type:ignore

        number = head.get(Metadata.NUMBER) or p_info["number"]
        person = str(head.get(Metadata.PERSON) or p_info["person"])

        is_reflex = bool(
            head.get(Metadata.REFLEX) == "Yes" or p_info["reflex"] or word_lower.endswith(("self", "selves"))
        )
        if p_info["poss"] is None:
            # Disambiguate "her" (possessive determiner vs accusative pronoun)
            is_poss = bool(head.get(Metadata.POSS) == "Yes" or tag == "PRP$" or dep == "poss")
        else:
            is_poss = bool(head.get(Metadata.POSS) == "Yes" or p_info["poss"] or dep == "poss")

        is_rel = bool(pron_type == "Rel" or tag in ("WP", "WP$") or word_lower in ("who", "whom", "whose"))
        sentences = doc_text.sentences
        sent_tokens = (
            sentences[node.sentence_index].tokens if 0 <= node.sentence_index < len(sentences) else span_tokens
        )
        is_pleonastic = _is_pleonastic_it(head, sent_tokens)

        feats = MentionFeatures(
            gender=gender,
            number=number,
            person=person,
            animacy=p_info["animacy"],
            is_pronoun=True,
            is_reflexive=is_reflex,
            is_possessive=is_poss,
            is_relative=is_rel,
            is_pleonastic=is_pleonastic,
            grammatical_role="possessor" if is_poss else role,
        )
        node.features = feats
        return feats

    # Non-pronoun NP (Noun / Proper Noun / Entity / Numeral)
    number = head.get(Metadata.NUMBER) or ("Plur" if tag in ("NNS", "NNPS") else "Sing")
    person = "3"
    gender: set[str] = set()
    animacy = "unknown"
    entity_type = ""

    # 1. Check attached ENTITY annotation or Ontology mapping
    ann = node.annotation
    if ann is not None and ann.type_ == AnnotationTypes.ENTITY:
        if not should_perform_coref(ann):
            ont_concept = get_ontology().get_ontology_concept_for_mapping(ann.mapping)
            if ont_concept in NO_COREF_ONTOLOGY_TYPES:
                feats = MentionFeatures(
                    gender=set(),
                    number=number,
                    person=person,
                    animacy="non_coref",
                    grammatical_role=role,
                )
                node.features = feats
                return feats

        entity_type = ann.value
        ont_type = (get_ontology().get_ontology_concept_for_mapping(ann.mapping) or "").lower()
        if Ontology.is_ontology_type(ont_type, "person") or entity_type.lower() in ("person", "per"):
            animacy = "animate"
            entity_type = entity_type or "Person"
        elif Ontology.is_ontology_type(ont_type, "organization") or entity_type.lower() in (
            "organization",
            "org",
        ):
            animacy = "collective"
            gender = {"Neut"}
        elif any(
            Ontology.is_ontology_type(ont_type, t) for t in ("geo_political_entity", "location", "facility", "product")
        ) or entity_type.lower() in ("gpe", "loc", "location", "facility", "fac", "product"):
            animacy = "inanimate"
            gender = {"Neut"}

    # 2. Check SpaCy token ENT_TYPE metadata
    ent_type_meta = head.get(Metadata.ENT_TYPE, "")
    if not ent_type_meta:
        for t in span_tokens:
            if t.get(Metadata.ENT_TYPE):
                ent_type_meta = t[Metadata.ENT_TYPE]
                break

    if ent_type_meta in NON_COREF_ENT_TYPES or pos == "NUM":
        feats = MentionFeatures(
            gender=set(),
            number=number,
            person=person,
            animacy="non_coref",
            grammatical_role=role,
        )
        node.features = feats
        return feats

    if animacy == "unknown":
        if ent_type_meta == "PERSON":
            animacy = "animate"
            entity_type = entity_type or "Person"
        elif ent_type_meta == "ORG":
            animacy = "collective"
            gender = {"Neut"}
            entity_type = entity_type or "Organization"
        elif ent_type_meta in ("GPE", "LOC", "FAC", "PRODUCT", "EVENT", "WORK_OF_ART", "LAW"):
            animacy = "inanimate"
            gender = {"Neut"}
            entity_type = entity_type or "Location"

    # 3. Check explicit morph Gender on head token
    if head.get(Metadata.GENDER):
        gender = {head[Metadata.GENDER]}  # type:ignore

    # 4. Check lexical tokens (titles, head noun, given names) for gender & animacy
    # Only inspect tokens belonging to the core head (skip pre-nominal possessor tokens)
    poss_idx = next((p.start for p in span_tokens if p.get(Metadata.RELATION) == "poss"), -1)
    core_tokens = [
        t for t in span_tokens if t.get(Metadata.RELATION) != "poss" and (poss_idx == -1 or t.start > poss_idx)
    ]
    if not core_tokens:
        core_tokens = [head]

    head_lemma = head.lemma.lower()
    if head_lemma in MASCULINE_WORDS or word_lower in MASCULINE_WORDS:
        gender = {"Masc"}
        animacy = "animate"
        entity_type = entity_type or "Person"
    elif head_lemma in FEMININE_WORDS or word_lower in FEMININE_WORDS:
        gender = {"Fem"}
        animacy = "animate"
        entity_type = entity_type or "Person"
    elif (
        head_lemma in ANIMATE_NEUTRAL_WORDS
        or word_lower in ANIMATE_NEUTRAL_WORDS
        or head_lemma in language.common_person_titles
        or word_lower in language.common_person_titles
    ):
        animacy = "animate"
        entity_type = entity_type or "Person"

    if not gender:
        for t in core_tokens:
            tl = t.content.lower().rstrip(".")
            if tl in ("mr", "sir", "lord", "king", "prince", "father", "fr"):
                gender = {"Masc"}
                animacy = "animate"
                entity_type = entity_type or "Person"
                break
            if tl in ("mrs", "ms", "miss", "lady", "madam", "queen", "princess"):
                gender = {"Fem"}
                animacy = "animate"
                entity_type = entity_type or "Person"
                break
            if t.value == "PROPN":
                if tl in MASCULINE_WORDS:
                    gender = {"Masc"}
                    animacy = "animate"
                    entity_type = entity_type or "Person"
                    break
                if tl in FEMININE_WORDS:
                    gender = {"Fem"}
                    animacy = "animate"
                    entity_type = entity_type or "Person"
                    break

    # 5. Finalize gender & animacy defaults for common nouns and proper nouns
    if animacy == "animate":
        if not gender:
            gender = {"Masc", "Fem"}
    elif animacy in ("inanimate", "collective"):
        if not gender:
            gender = {"Neut"}
    else:
        if pos == "NOUN":
            animacy = "inanimate"
            gender = {"Neut"}
        elif pos == "PROPN":
            animacy = "any"
            gender = {"Masc", "Fem", "Neut"}
        else:
            animacy = "inanimate"
            gender = {"Neut"}

    feats = MentionFeatures(
        gender=gender,
        number=number,
        person=person,
        animacy=animacy,
        is_pronoun=False,
        grammatical_role=role,
        entity_type=entity_type or "MISC",
    )
    node.features = feats
    return feats


def _has_np_or_s_between(node: ConstituentNode, ancestor: ConstituentNode) -> bool:
    """Return True if there is at least one NP or S node strictly between node and ancestor."""
    curr = node.parent
    while curr is not None and curr is not ancestor:
        if curr.label in ("NP", "S"):
            return True
        curr = curr.parent
    return False


def _bfs_below_x_left_of_path(
    x_node: ConstituentNode,
    path_nodes: list[ConstituentNode],
    require_intervening_np_or_s: bool,
) -> list[tuple[ConstituentNode, int]]:
    """
    Traverse all branches below x_node that are to the left of path `path_nodes`
    in a left-to-right, breadth-first manner (ordered by depth from x_node, then left-to-right).

    `path_nodes` is ordered from the starting NP up to `x_node`: [start_node, ..., x_node].
    """
    path_set = {id(n): n for n in path_nodes}
    start_node = path_nodes[0]
    proposals: list[tuple[ConstituentNode, int]] = []
    queue: deque[tuple[ConstituentNode, int]] = deque([(x_node, 0)])

    while queue:
        level_size = len(queue)
        level_nps: list[tuple[ConstituentNode, int]] = []

        for _ in range(level_size):
            curr, depth = queue.popleft()
            if curr is not x_node and id(curr) not in path_set and curr.label == "NP":
                if not require_intervening_np_or_s or _has_np_or_s_between(curr, x_node):
                    level_nps.append((curr, depth))

            if id(curr) in path_set:
                for child in curr.children:
                    if id(child) in path_set:
                        # Enqueue the path child itself (unless it is the origin pronoun node)
                        # so we also explore branches to the left of path inside `child` (e.g. inside VP)
                        if child is not start_node:
                            queue.append((child, depth + 1))
                        break
                    queue.append((child, depth + 1))
            else:
                for child in curr.children:
                    queue.append((child, depth + 1))

        # Within the same breadth-first depth level, prioritize subjects over non-subjects
        # while preserving left-to-right order among equals.
        level_nps.sort(
            key=lambda item: (
                GRAMMATICAL_ROLE_PRIORITY.get(item[0].grammatical_role, 5),
                item[0].start,
            )
        )
        proposals.extend(level_nps)

    return proposals


def _bfs_below_x_right_of_path_bounded(
    x_node: ConstituentNode,
    path_nodes: list[ConstituentNode],
) -> list[tuple[ConstituentNode, int]]:
    """
    Hobbs Step 8: Traverse all branches below x_node to the right of path p
    in a left-to-right, breadth-first manner, but do NOT go below any NP or S node encountered.
    """
    path_set = {id(n): n for n in path_nodes}
    start_node = path_nodes[0]
    proposals: list[tuple[ConstituentNode, int]] = []
    queue: deque[tuple[ConstituentNode, int]] = deque([(x_node, 0)])

    while queue:
        curr, depth = queue.popleft()
        if curr is not x_node and id(curr) not in path_set:
            if curr.label == "NP":
                proposals.append((curr, depth))
                continue  # Do not go below any NP node encountered
            if curr.label == "S":
                continue  # Do not go below any S node encountered

        if id(curr) in path_set:
            seen_path_child = False
            for child in curr.children:
                if id(child) in path_set:
                    seen_path_child = True
                    if child is not start_node and child.label not in ("NP", "S"):
                        queue.append((child, depth + 1))
                    continue
                if seen_path_child:
                    queue.append((child, depth + 1))
        else:
            for child in curr.children:
                queue.append((child, depth + 1))

    return proposals


def _bfs_full_tree(root_node: ConstituentNode) -> list[tuple[ConstituentNode, int]]:
    """
    Hobbs Step 4: Traverse a preceding sentence's parse tree in a left-to-right,
    breadth-first manner, proposing every NP encountered.
    """
    proposals: list[tuple[ConstituentNode, int]] = []
    queue: deque[tuple[ConstituentNode, int]] = deque([(root_node, 0)])

    while queue:
        level_size = len(queue)
        level_nps: list[tuple[ConstituentNode, int]] = []

        for _ in range(level_size):
            curr, depth = queue.popleft()
            if curr.label == "NP":
                level_nps.append((curr, depth))
            for child in curr.children:
                queue.append((child, depth + 1))

        level_nps.sort(
            key=lambda item: (
                GRAMMATICAL_ROLE_PRIORITY.get(item[0].grammatical_role, 5),
                item[0].start,
            )
        )
        proposals.extend(level_nps)

    return proposals


def check_agreement(
    pronoun_features: MentionFeatures,
    candidate_features: MentionFeatures,
    allow_collective_plural: bool = False,
) -> bool:
    """
    Verify morphological and semantic agreement between a target pronoun and a candidate NP:
    - Non-coreferential types (dates, numbers, money, pleonastic 'it') are rejected
    - Person agreement (1st, 2nd, 3rd)
    - Number agreement (Sing vs Plur)
    - Gender agreement (Masc, Fem, Neut)
    - Animacy agreement (animate vs inanimate)
    """
    if pronoun_features.is_pleonastic or candidate_features.animacy == "non_coref":
        return False

    # Person agreement
    if pronoun_features.person != candidate_features.person:
        return False

    # Number agreement
    if pronoun_features.number != "any" and candidate_features.number != "any":
        if pronoun_features.number != candidate_features.number:
            if not (
                allow_collective_plural
                and pronoun_features.number == "Plur"
                and candidate_features.animacy == "collective"
            ):
                return False

    # Animacy agreement
    if pronoun_features.animacy == "animate":
        if candidate_features.animacy in ("inanimate", "collective"):
            return False
    elif pronoun_features.animacy == "inanimate":
        if candidate_features.animacy == "animate":
            return False

    # Gender agreement
    if pronoun_features.gender and candidate_features.gender:
        if not (pronoun_features.gender & candidate_features.gender):
            if not (
                allow_collective_plural
                and pronoun_features.number == "Plur"
                and candidate_features.animacy == "collective"
            ):
                return False

    return True


def check_binding_constraints(
    pronoun_node: ConstituentNode,
    pronoun_features: MentionFeatures,
    candidate_node: ConstituentNode,
    x_node: ConstituentNode,
    is_first_climb: bool,
) -> bool:
    """
    Apply Chomsky's Binding Theory constraints:
    - i-within-i filter: A pronoun cannot corefer with a node that dominates it or is identical to it.
    - Condition A (Reflexives): Must be bound within the local governing category (same clause S or
      possessor-bearing NP). Cannot bind across finite clause or sentence boundaries.
    - Condition B (Non-reflexive pronouns): Must be free in its minimal governing category (cannot
      be bound in Step 3 without an intervening NP or S node).
    """
    if candidate_node is pronoun_node:
        return False

    # i-within-i filter: candidate NP cannot contain the pronoun as its own specifier/possessor/head
    if candidate_node.dominates(pronoun_node):
        if not pronoun_features.is_relative:
            return False
        if candidate_node.head_token is pronoun_node.head_token:
            return False

    if pronoun_node.dominates(candidate_node):
        return False

    if pronoun_features.is_reflexive:
        # Principle A: candidate must be in the same sentence and within x_node
        if candidate_node.sentence_index != pronoun_node.sentence_index:
            return False
        if not x_node.dominates(candidate_node):
            return False
        if candidate_node.start >= pronoun_node.start:
            return False
        return True

    # Principle B for non-reflexive pronouns on the first climb to X
    if is_first_climb and not pronoun_features.is_possessive:
        if not _has_np_or_s_between(candidate_node, x_node):
            return False

    return True


def _follow_antecedent_chain(node: ConstituentNode, antecedent_chain: dict[int, ConstituentNode]) -> ConstituentNode:
    """Follow `antecedent_chain` from `node` to its canonical antecedent, stopping on cycles."""
    canonical_node = node
    visited_chain: set[int] = {id(canonical_node)}
    while id(canonical_node) in antecedent_chain:
        nxt_node = antecedent_chain[id(canonical_node)]
        if id(nxt_node) in visited_chain:
            break
        visited_chain.add(id(nxt_node))
        canonical_node = nxt_node
    return canonical_node


def _is_singular_pronoun(tokens: list[TextAnnotation], idx: int, forms: frozenset[str]) -> bool:
    """Return True if `tokens[idx]` is a real pronoun among `forms` (lowercase).

    Excludes look-alikes: the verb "mine", the noun "mine" with nominal modifiers, and tokens
    inside a multi-token named entity (e.g. the numeral in "World War I").
    """
    token = tokens[idx]
    if token.content.lower() not in forms or token.value == "VERB":
        return False
    if token.value == "NOUN" and any(child.dep in NOMINAL_MODIFIER_RELATIONS for child in token.children):
        return False
    ent_type = token.get(Metadata.ENT_TYPE, None)
    if ent_type:
        neighbours = tokens[max(idx - 1, 0) : idx] + tokens[idx + 1 : idx + 2]
        if any(n.get(Metadata.ENT_TYPE, None) == ent_type for n in neighbours):
            return False
    return True


def _mention_np(
    nps_by_sentence: dict[int, list[ConstituentNode]], mention: TextAnnotation
) -> ConstituentNode | None:
    """Return the largest NP headed by the `mention` token, or the smallest NP containing it.

    `nps_by_sentence` maps a sentence index to that sentence's NPs, so only the mention's own
    sentence is searched. A name outside every NP (e.g. a transcript label `JOHNSON:` parsed as an
    adverb) gets a single-token NP of its own; any other mention outside every NP gets None.
    """
    containing = [n for n in nps_by_sentence.get(mention.sentence_index, []) if n.start <= mention.start < n.end]
    headed = [n for n in containing if n.head_token is not None and n.head_token.start == mention.start]
    if headed:
        return max(headed, key=lambda n: n.end - n.start)
    if containing:
        return min(containing, key=lambda n: n.end - n.start)
    if mention.value != "PROPN" and mention.get(Metadata.ENT_TYPE, None) != "PERSON":
        return None
    return ConstituentNode(
        label="NP",
        start=mention.start,
        end=mention.start + 1,
        sentence_index=mention.sentence_index,
        head_token=mention,
    )


def _quote_link(
    nps_by_sentence: dict[int, list[ConstituentNode]],
    person: TextAnnotation,
    antecedent_chain: dict[int, ConstituentNode],
) -> tuple[ConstituentNode, HobbsCandidate] | None:
    """Return the canonical antecedent and candidate a quoted pronoun links to for `person`, or None.

    `person` is a quote's speaker or addressee token; a pronoun one passes on its own antecedent.
    """
    node = _mention_np(nps_by_sentence, person)
    if node is None:
        return None
    candidate = HobbsCandidate(
        node=node,
        sentence_distance=0,
        hobbs_distance=0,
        tree_depth=0,
        grammatical_role=node.grammatical_role,
    )
    return _follow_antecedent_chain(node, antecedent_chain), candidate


def _same_person(first: ConstituentNode, second: ConstituentNode) -> bool:
    """Whether two canonical mentions name the same person: the same node or span, or the same text."""
    if first is second or (first.start, first.end) == (second.start, second.end):
        return True
    first_text = " ".join(first.text.split()).casefold()
    return bool(first_text) and first_text == " ".join(second.text.split()).casefold()


class HobbsCoref:
    """
    Hobbs' (1978) syntax-based pronoun coreference resolution algorithm.

    Operates on constituent parse trees synthesized for each sentence in a Document,
    applying breadth-first left-to-right tree search together with agreement,
    binding theory, grammatical role salience, and recency constraints.
    """

    def __init__(self, max_sentence_distance: int = 10) -> None:
        self.max_sentence_distance = max_sentence_distance

    def generate_candidates(
        self,
        pronoun_node: ConstituentNode,
        sentence_trees: list[ConstituentNode],
        tree_idx: int,
        language_code: str = "en",
    ) -> list[HobbsCandidate]:
        """
        Execute Steps 1-9 of Hobbs' algorithm starting from `pronoun_node`,
        returning all valid candidate NPs in Hobbs proposal order.
        """
        pronoun_feats = extract_mention_features(pronoun_node, language_code)
        if pronoun_feats.is_pleonastic:
            return []

        candidates: list[HobbsCandidate] = []
        seen_nodes: set[int] = set()
        hobbs_step_counter = 0

        def _try_propose(
            cand_node: ConstituentNode,
            x_node: ConstituentNode,
            sent_dist: int,
            depth: int,
            is_first_climb: bool,
        ) -> None:
            nonlocal hobbs_step_counter
            if id(cand_node) in seen_nodes:
                return
            seen_nodes.add(id(cand_node))
            hobbs_step_counter += 1

            if not check_binding_constraints(
                pronoun_node=pronoun_node,
                pronoun_features=pronoun_feats,
                candidate_node=cand_node,
                x_node=x_node,
                is_first_climb=is_first_climb,
            ):
                return

            cand_feats = extract_mention_features(cand_node, language_code)
            if not check_agreement(pronoun_feats, cand_feats):
                return

            candidates.append(
                HobbsCandidate(
                    node=cand_node,
                    sentence_distance=sent_dist,
                    hobbs_distance=hobbs_step_counter,
                    tree_depth=depth,
                    grammatical_role=cand_node.grammatical_role,
                )
            )

        # Step 1: Begin at the NP node that immediately dominates the pronoun
        curr_node = pronoun_node

        # Step 2: Go up the tree to the first NP or S node encountered. Call this node X, and path p.
        path: list[ConstituentNode] = [curr_node]
        parent = curr_node.parent
        while parent is not None and parent.label not in ("NP", "S"):
            path.append(parent)
            parent = parent.parent

        if parent is None:
            return []

        x_node = parent
        path.append(x_node)

        # Handle Reflexives (Binding Principle A)
        if pronoun_feats.is_reflexive:
            while x_node.label == "NP":
                proposals = _bfs_below_x_left_of_path(x_node, path, require_intervening_np_or_s=False)
                for cand_node, depth in proposals:
                    _try_propose(cand_node, x_node, sent_dist=0, depth=depth, is_first_climb=True)
                if candidates:
                    return candidates
                nxt = x_node.parent
                while nxt is not None and nxt.label not in ("NP", "S"):
                    path.append(nxt)
                    nxt = nxt.parent
                if nxt is None:
                    return candidates
                x_node = nxt
                path.append(x_node)

            proposals = _bfs_below_x_left_of_path(x_node, path, require_intervening_np_or_s=False)
            for cand_node, depth in proposals:
                _try_propose(cand_node, x_node, sent_dist=0, depth=depth, is_first_climb=True)

            if not candidates and not x_node.has_explicit_subject and not x_node.is_root_s:
                nxt = x_node.parent
                while nxt is not None and nxt.label != "S":
                    path.append(nxt)
                    nxt = nxt.parent
                if nxt is not None:
                    x_node = nxt
                    path.append(x_node)
                    proposals = _bfs_below_x_left_of_path(x_node, path, require_intervening_np_or_s=False)
                    for cand_node, depth in proposals:
                        _try_propose(cand_node, x_node, sent_dist=0, depth=depth, is_first_climb=True)

            return candidates

        # Step 3: Traverse all branches below X to the left of path p in a left-to-right,
        # breadth-first manner. Propose any NP encountered that has an NP or S node between it and X.
        step3_proposals = _bfs_below_x_left_of_path(
            x_node,
            path,
            require_intervening_np_or_s=True,
        )
        for cand_node, depth in step3_proposals:
            _try_propose(cand_node, x_node, sent_dist=0, depth=depth, is_first_climb=True)

        # Loop Steps 4-9
        while not x_node.is_root_s and x_node.parent is not None:
            # Step 5: From node X, go up the tree to the next NP or S node encountered.
            nxt = x_node.parent
            while nxt is not None and nxt.label not in ("NP", "S"):
                path.append(nxt)
                nxt = nxt.parent
            if nxt is None:
                break
            x_node = nxt
            path.append(x_node)

            # Step 6: If X is an NP node and the path p to X did not pass through the
            # N_BAR (Nominal) node immediately dominated by X, propose X as the antecedent.
            if x_node.label == "NP":
                passed_through_n_bar = any(n.label == "N_BAR" and n.parent is x_node for n in path)
                if not passed_through_n_bar:
                    _try_propose(x_node, x_node, sent_dist=0, depth=0, is_first_climb=False)

            # Step 7: Traverse all branches below X to the left of path p in a
            # left-to-right, breadth-first manner. Propose any NP encountered.
            step7_proposals = _bfs_below_x_left_of_path(
                x_node,
                path,
                require_intervening_np_or_s=False,
            )
            for cand_node, depth in step7_proposals:
                _try_propose(cand_node, x_node, sent_dist=0, depth=depth, is_first_climb=False)

            # Step 8: If X is an S node, traverse all branches below X to the right of path p
            # in a left-to-right, breadth-first manner without going below any NP or S node.
            if x_node.label == "S":
                step8_proposals = _bfs_below_x_right_of_path_bounded(x_node, path)
                for cand_node, depth in step8_proposals:
                    _try_propose(cand_node, x_node, sent_dist=0, depth=depth, is_first_climb=False)

        # Step 4: X is the highest S node in the sentence.
        # Traverse the parse trees of previous sentences in order of recency (most recent first),
        # scanning each tree left-to-right and breadth-first.
        if not pronoun_feats.is_relative:
            min_idx = max(0, tree_idx - self.max_sentence_distance)
            for prev_idx in range(tree_idx - 1, min_idx - 1, -1):
                prev_tree = sentence_trees[prev_idx]
                sent_dist = tree_idx - prev_idx
                prev_proposals = _bfs_full_tree(prev_tree)
                for cand_node, depth in prev_proposals:
                    _try_propose(
                        cand_node,
                        prev_tree,
                        sent_dist=sent_dist,
                        depth=depth,
                        is_first_climb=False,
                    )

        return candidates

    def resolve_document_pronouns(
        self,
        document: Document,
    ) -> list[tuple[ConstituentNode, ConstituentNode, list[HobbsCandidate]]]:
        """
        Build constituent trees for all sentences in `document` and resolve pronouns
        using Hobbs' algorithm.

        Returns a list of `(pronoun_node, resolved_antecedent_node, all_candidates)`.
        """
        if document.text is None:
            return []

        language_code = document.language
        sentence_trees: list[ConstituentNode] = []
        for sent in document.text.sentences:
            tree = build_constituent_tree(sent)
            if tree is not None:
                sentence_trees.append(tree)

        if not sentence_trees:
            return []

        language = get_language(language_code)
        quotes, speech_of_token = find_speech_contexts(
            document.text.tokens, language.speech_verbs, language.attribution_phrases, language.common_person_titles
        )
        quote_spans = find_quote_spans(document.text.tokens)
        quote_of_token: list[tuple[int, int] | None] = [None] * len(document.text.tokens)
        for start, end in quote_spans:
            quote_of_token[start:end] = [(start, end)] * (end - start)
        antecedent_chain: dict[int, ConstituentNode] = {}
        resolutions: list[tuple[ConstituentNode, ConstituentNode, list[HobbsCandidate]]] = []

        for tree_idx, tree in enumerate(sentence_trees):
            all_nps = [n for n in tree.iter_bfs() if n.label == "NP"]
            all_nps.sort(key=lambda n: (n.start, n.end))

            for np_node in all_nps:
                feats = extract_mention_features(np_node, language_code)
                if not feats.is_pronoun or feats.is_pleonastic:
                    continue

                candidates = self.generate_candidates(
                    pronoun_node=np_node,
                    sentence_trees=sentence_trees,
                    tree_idx=tree_idx,
                    language_code=language_code,
                )
                if feats.person == "1":
                    # A speaker's "I" never links to another speaker's: keep first-person candidates
                    # from the pronoun's own speech context, quoted or unquoted (narration is a context too).
                    candidates = [
                        c
                        for c in candidates
                        if speech_of_token[c.node.start] == speech_of_token[np_node.start]
                        or extract_mention_features(c.node, language_code).person != "1"
                    ]
                elif feats.person == "2":
                    # A "you" never links to a "you" across a quote boundary: keep second-person
                    # candidates from the pronoun's own closed quote, or from narration for narration.
                    candidates = [
                        c
                        for c in candidates
                        if quote_of_token[c.node.start] == quote_of_token[np_node.start]
                        or extract_mention_features(c.node, language_code).person != "2"
                    ]
                if not candidates:
                    continue

                canonical_node = _follow_antecedent_chain(candidates[0].node, antecedent_chain)
                antecedent_chain[id(np_node)] = canonical_node

                canon_feats = extract_mention_features(canonical_node, language_code)
                if canon_feats.gender and len(feats.gender) > len(canon_feats.gender):
                    feats.gender = set(canon_feats.gender)
                if canon_feats.entity_type:
                    feats.entity_type = canon_feats.entity_type

                resolutions.append((np_node, canonical_node, candidates))

        if quotes or quote_spans:
            self._link_quoted_pronouns(
                document.text.tokens,
                sentence_trees,
                quotes,
                quote_spans,
                speech_of_token,
                antecedent_chain,
                resolutions,
            )

        return resolutions

    def _link_quoted_pronouns(
        self,
        tokens: list[TextAnnotation],
        sentence_trees: list[ConstituentNode],
        quotes: list[AttributedQuote],
        quote_spans: list[tuple[int, int]],
        speech_of_token: QuoteMap,
        antecedent_chain: dict[int, ConstituentNode],
        resolutions: list[tuple[ConstituentNode, ConstituentNode, list[HobbsCandidate]]],
    ) -> None:
        """
        Resolve singular first- and second-person pronouns inside speech contexts.

        First person resolves to the speaker of an attributed quote or unquoted direct speech.
        Second person inside a closed quote (`quote_spans`) resolves to the quote's addressee;
        with no addressee, or an addressee that is the speaker, it loses any earlier resolution,
        so it never resolves to the speaker or to another quoted "you". Second person in unquoted
        direct speech keeps its normal resolution. Runs after normal resolution so a pronoun
        speaker or addressee passes on its own antecedent, and replaces any earlier resolution of
        the pronoun. Enclosing speech is linked before the quotes nested in it, so a nested
        quote's pronoun speaker or addressee passes on the antecedent it got from the enclosing
        speaker. Plural first person is untouched.
        """
        nps_by_sentence: dict[int, list[ConstituentNode]] = {}
        np_by_span: dict[tuple[int, int], ConstituentNode] = {}
        for tree in sentence_trees:
            for n in tree.iter_bfs():
                if n.label == "NP":
                    nps_by_sentence.setdefault(n.sentence_index, []).append(n)
                    np_by_span[(n.start, n.end)] = n
        resolution_idx = {id(pron): idx for idx, (pron, _, _) in enumerate(resolutions)}
        unresolved: set[int] = set()

        attributed = {(quote.start, quote.end): quote for quote in quotes}
        is_quote = set(quote_spans)
        contexts: list[tuple[int, int]] = sorted(attributed.keys() | is_quote, key=lambda span: (span[0], -span[1]))

        for span in contexts:
            start, end = span
            quote = attributed.get(span)
            quoted = span in is_quote
            speaker_link = None if quote is None else _quote_link(nps_by_sentence, quote.speaker, antecedent_chain)
            addressee = None if quote is None else quote.addressee
            addressee_link = None if addressee is None else _quote_link(nps_by_sentence, addressee, antecedent_chain)
            if (
                speaker_link is not None
                and addressee_link is not None
                and _same_person(speaker_link[0], addressee_link[0])
            ):
                addressee_link = None

            for idx in range(start, end):
                # A quote inside labelled speech keeps its own speaker
                if speech_of_token[idx] != span:
                    continue
                second_person = False
                if _is_singular_pronoun(tokens, idx, FIRST_PERSON_SINGULAR):
                    if quote is None:
                        continue
                    link = speaker_link
                elif quoted and _is_singular_pronoun(tokens, idx, SECOND_PERSON_SINGULAR):
                    link, second_person = addressee_link, True
                else:
                    continue
                token = tokens[idx]
                # spaCy may not parse a pronoun as an NP (e.g. predicative "mine" tagged JJ)
                np_node = np_by_span.get((idx, idx + 1)) or ConstituentNode(
                    label="NP", start=idx, end=idx + 1, sentence_index=token.sentence_index, head_token=token
                )
                if link is None:
                    if second_person:
                        # No addressee to link to: never fall back to the speaker or another quoted "you"
                        antecedent_chain.pop(id(np_node), None)
                        unresolved.add(id(np_node))
                    continue

                canonical_node, candidate = link
                antecedent_chain[id(np_node)] = canonical_node
                unresolved.discard(id(np_node))
                resolution = (np_node, canonical_node, [candidate])
                if id(np_node) in resolution_idx:
                    resolutions[resolution_idx[id(np_node)]] = resolution
                else:
                    resolution_idx[id(np_node)] = len(resolutions)
                    resolutions.append(resolution)

        if unresolved:
            resolutions[:] = [r for r in resolutions if id(r[0]) not in unresolved]

    def perform_coref(self, document: Document) -> None:
        """
        Run Hobbs' coreference resolution on `document` and attach coreference
        metadata and entity annotations to `document.text`.
        """
        if document.text is None:
            return

        resolutions = self.resolve_document_pronouns(document)
        if not resolutions:
            return

        language_code = document.language
        text_obj = document.text

        entity_by_span: dict[tuple[int, int], TextAnnotation] = {}
        for ent in text_obj.entities:
            entity_by_span[(ent.start, ent.end)] = ent

        clusters_by_antecedent: dict[tuple[int, int], tuple[ConstituentNode, list[ConstituentNode]]] = {}
        for pron_node, ant_node, _ in resolutions:
            key = (ant_node.start, ant_node.end)
            if key not in clusters_by_antecedent:
                clusters_by_antecedent[key] = (ant_node, [])
            clusters_by_antecedent[key][1].append(pron_node)

        for (ant_start, ant_end), (ant_node, pron_nodes) in clusters_by_antecedent.items():
            ant_feats = extract_mention_features(ant_node, language_code)
            canonical_type = ant_feats.entity_type or "MISC"
            existing_ent = entity_by_span.get((ant_start, ant_end))
            if existing_ent is not None and existing_ent.value:
                canonical_type = existing_ent.value
            elif ant_node.annotation is not None and ant_node.annotation.type_ == AnnotationTypes.ENTITY:
                canonical_type = ant_node.annotation.value or canonical_type

            if existing_ent is not None:
                canonical_mention = existing_ent
                if not canonical_mention.value:
                    canonical_mention.value = canonical_type
            else:
                span_tokens = text_obj.tokens[ant_start:ant_end]
                if not span_tokens:
                    continue
                start_char = span_tokens[0].get(Metadata.START_CHAR, 0)
                end_char = span_tokens[-1].get(Metadata.END_CHAR, 0)
                content = (
                    text_obj.content[start_char:end_char]
                    if end_char > start_char
                    else " ".join(t.content for t in span_tokens)
                )
                emb = np.mean([t.embedding for t in span_tokens], axis=0)
                canonical_mention = text_obj.add_annotation(
                    content=content,
                    start=ant_start,
                    end=ant_end,
                    sentence_index=ant_node.sentence_index,
                    type_=AnnotationTypes.ENTITY.value,
                    value=canonical_type,
                    source=format_source("coref", package_version()),
                    embedding=emb,
                )
                entity_by_span[(ant_start, ant_end)] = canonical_mention

            for pron_node in pron_nodes:
                p_start, p_end = pron_node.start, pron_node.end
                if (p_start, p_end) == (ant_start, ant_end):
                    continue

                for tok in text_obj.tokens[p_start:p_end]:
                    tok[Metadata.COREF] = canonical_mention.id
                    tok[Metadata.COREF_TEXT] = canonical_mention.normalized

                existing_pron_ent = entity_by_span.get((p_start, p_end))
                if existing_pron_ent is not None:
                    existing_pron_ent.value = canonical_type
                    existing_pron_ent[Metadata.COREF] = canonical_mention.id
                    existing_pron_ent[Metadata.COREF_TEXT] = canonical_mention.normalized
                else:
                    p_tokens = text_obj.tokens[p_start:p_end]
                    if not p_tokens:
                        continue
                    p_start_char = p_tokens[0].get(Metadata.START_CHAR, 0)
                    p_end_char = p_tokens[-1].get(Metadata.END_CHAR, 0)
                    p_content = (
                        text_obj.content[p_start_char:p_end_char]
                        if p_end_char > p_start_char
                        else " ".join(t.content for t in p_tokens)
                    )
                    p_emb = np.mean([t.embedding for t in p_tokens], axis=0)
                    pron_ent = text_obj.add_annotation(
                        content=p_content,
                        start=p_start,
                        end=p_end,
                        sentence_index=pron_node.sentence_index,
                        type_=AnnotationTypes.ENTITY.value,
                        value=canonical_type,
                        source=format_source("coref", package_version()),
                        embedding=p_emb,
                        metadata_json={
                            Metadata.COREF: canonical_mention.id,
                            Metadata.COREF_TEXT: canonical_mention.normalized,
                        },
                    )
                    entity_by_span[(p_start, p_end)] = pron_ent

        text_obj.clear_cache()


_hobbs_coref: HobbsCoref | None = None
_hobbs_lock = threading.Lock()


def get_hobbs_coref_model() -> HobbsCoref:
    """Return the shared Hobbs coreference model."""
    global _hobbs_coref
    with _hobbs_lock:
        if _hobbs_coref is None:
            _hobbs_coref = HobbsCoref()
        return _hobbs_coref
