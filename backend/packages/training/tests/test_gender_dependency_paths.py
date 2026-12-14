"""Story 108: Bergsma and Lin dependency-path bootstrapping over parsed text.

AC1 (possessive, reflexive, subject-clause, and honorific patterns), AC2 (phrase, head-lemma, and given-name keys),
AC6 (synthetic sentences built by hand, no spaCy model loaded).
"""

import pytest
from spacy.tokens import Doc
from spacy.vocab import Vocab

from lang3s.training.coref.dependency_paths import extract_counts
from lang3s.training.coref.gender_counts import GenderData

# Each token: (word, head index, dep, pos, lemma, ent IOB tag)
Token = tuple[str, int, str, str, str, str]


def make_doc(tokens: list[Token]) -> Doc:
    words, heads, deps, pos, lemmas, ents = (list(column) for column in zip(*tokens, strict=True))
    return Doc(Vocab(), words=words, heads=heads, deps=deps, pos=pos, lemmas=lemmas, ents=ents)


def john_smith_lost_his_keys() -> Doc:
    return make_doc(
        [
            ("John", 1, "compound", "PROPN", "John", "B-PERSON"),
            ("Smith", 2, "nsubj", "PROPN", "Smith", "I-PERSON"),
            ("lost", 2, "ROOT", "VERB", "lose", "O"),
            ("his", 4, "poss", "PRON", "his", "O"),
            ("keys", 2, "dobj", "NOUN", "key", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )


def mary_saw_herself() -> Doc:
    return make_doc(
        [
            ("Mary", 1, "nsubj", "PROPN", "Mary", "B-PERSON"),
            ("saw", 1, "ROOT", "VERB", "see", "O"),
            ("herself", 1, "dobj", "PRON", "herself", "O"),
            (".", 1, "punct", "PUNCT", ".", "O"),
        ]
    )


def the_noun_said_pronoun_left(noun: str, lemma: str, pronoun: str) -> Doc:
    return make_doc(
        [
            ("The", 1, "det", "DET", "the", "O"),
            (noun, 2, "nsubj", "NOUN", lemma, "O"),
            ("said", 2, "ROOT", "VERB", "say", "O"),
            (pronoun, 4, "nsubj", "PRON", pronoun.lower(), "O"),
            ("left", 2, "ccomp", "VERB", "leave", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )


def assert_empty(data: GenderData) -> None:
    assert data.phrases == {}
    assert data.heads == {}
    assert data.given_names == {}


# --- AC1: possessive co-argument --------------------------------------------------------------------------------


def test_possessive_co_argument_credits_subject_with_pronoun_slot():
    data = extract_counts([john_smith_lost_his_keys()])
    assert data.phrases == {"john smith": [1, 0, 0, 0]}
    assert data.heads == {"smith": [1, 0, 0, 0]}
    assert data.given_names == {"john": [1, 0, 0, 0]}


def test_possessive_neutral_pronoun_with_compound_common_noun():
    # "The software company lost its lead ." -> phrase keeps the compound, drops the determiner
    doc = make_doc(
        [
            ("The", 2, "det", "DET", "the", "O"),
            ("software", 2, "compound", "NOUN", "software", "O"),
            ("company", 3, "nsubj", "NOUN", "company", "O"),
            ("lost", 3, "ROOT", "VERB", "lose", "O"),
            ("its", 5, "poss", "PRON", "its", "O"),
            ("lead", 3, "dobj", "NOUN", "lead", "O"),
            (".", 3, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"software company": [0, 0, 1, 0]}
    assert data.heads == {"company": [0, 0, 1, 0]}
    assert data.given_names == {}


def test_possessive_noun_that_is_not_a_pronoun_is_ignored():
    # "John lost Mary 's keys ." has no possessive pronoun, so nothing is learned
    doc = make_doc(
        [
            ("John", 1, "nsubj", "PROPN", "John", "B-PERSON"),
            ("lost", 1, "ROOT", "VERB", "lose", "O"),
            ("Mary", 4, "poss", "PROPN", "Mary", "B-PERSON"),
            ("'s", 2, "case", "PART", "'s", "O"),
            ("keys", 1, "dobj", "NOUN", "key", "O"),
            (".", 1, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


def test_pronoun_subjects_are_never_credited():
    # "He lost his keys ." must not produce an entry for "he"
    doc = make_doc(
        [
            ("He", 1, "nsubj", "PRON", "he", "O"),
            ("lost", 1, "ROOT", "VERB", "lose", "O"),
            ("his", 3, "poss", "PRON", "his", "O"),
            ("keys", 1, "dobj", "NOUN", "key", "O"),
            (".", 1, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


# --- AC1: reflexive ---------------------------------------------------------------------------------------------


def test_reflexive_object_credits_subject():
    data = extract_counts([mary_saw_herself()])
    assert data.phrases == {"mary": [0, 1, 0, 0]}
    assert data.heads == {"mary": [0, 1, 0, 0]}


def test_single_token_person_produces_no_given_name():
    data = extract_counts([mary_saw_herself()])
    assert data.given_names == {}


def test_plural_reflexive_uses_lemmatized_head():
    # "The kids hurt themselves ."
    doc = make_doc(
        [
            ("The", 1, "det", "DET", "the", "O"),
            ("kids", 2, "nsubj", "NOUN", "kid", "O"),
            ("hurt", 2, "ROOT", "VERB", "hurt", "O"),
            ("themselves", 2, "dobj", "PRON", "themselves", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"kids": [0, 0, 0, 1]}
    assert data.heads == {"kid": [0, 0, 0, 1]}


def test_non_reflexive_pronoun_object_is_ignored():
    # "Mary saw her ." : "her" is not reflexive, so the object says nothing about Mary
    doc = make_doc(
        [
            ("Mary", 1, "nsubj", "PROPN", "Mary", "B-PERSON"),
            ("saw", 1, "ROOT", "VERB", "see", "O"),
            ("her", 1, "dobj", "PRON", "she", "O"),
            (".", 1, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


# --- AC1: subject-clause pronoun --------------------------------------------------------------------------------


def test_subject_clause_pronoun_credits_main_subject_without_determiner():
    data = extract_counts([the_noun_said_pronoun_left("doctor", "doctor", "she")])
    assert data.phrases == {"doctor": [0, 1, 0, 0]}
    assert data.heads == {"doctor": [0, 1, 0, 0]}
    assert data.given_names == {}


def test_subject_clause_pronoun_is_case_insensitive_and_head_is_lemmatized():
    data = extract_counts([the_noun_said_pronoun_left("Doctors", "doctor", "They")])
    assert data.phrases == {"doctors": [0, 0, 0, 1]}
    assert data.heads == {"doctor": [0, 0, 0, 1]}


def test_subject_clause_with_non_pronoun_subject_is_ignored():
    # "The doctor said Mary left ."
    doc = make_doc(
        [
            ("The", 1, "det", "DET", "the", "O"),
            ("doctor", 2, "nsubj", "NOUN", "doctor", "O"),
            ("said", 2, "ROOT", "VERB", "say", "O"),
            ("Mary", 4, "nsubj", "PROPN", "Mary", "B-PERSON"),
            ("left", 2, "ccomp", "VERB", "leave", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


# --- AC1: honorific prefixes ------------------------------------------------------------------------------------


def test_honorific_credits_name_and_is_excluded_from_keys():
    # "Mr. Patel arrived ." with the honorific inside the PERSON span
    doc = make_doc(
        [
            ("Mr.", 1, "compound", "PROPN", "Mr.", "B-PERSON"),
            ("Patel", 2, "nsubj", "PROPN", "Patel", "I-PERSON"),
            ("arrived", 2, "ROOT", "VERB", "arrive", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"patel": [1, 0, 0, 0]}
    assert data.heads == {"patel": [1, 0, 0, 0]}
    # Once the honorific is removed only one token is left, so there is no given name (and never "mr.")
    assert data.given_names == {}


def test_female_honorific_outside_entity_span():
    # "Mrs Smith arrived ." with only "Smith" tagged as PERSON
    doc = make_doc(
        [
            ("Mrs", 1, "compound", "PROPN", "Mrs", "O"),
            ("Smith", 2, "nsubj", "PROPN", "Smith", "B-PERSON"),
            ("arrived", 2, "ROOT", "VERB", "arrive", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"smith": [0, 1, 0, 0]}
    assert data.heads == {"smith": [0, 1, 0, 0]}


def test_honorific_before_full_name_yields_given_name_after_the_honorific():
    # "Ms. Jane Doe arrived ."
    doc = make_doc(
        [
            ("Ms.", 2, "compound", "PROPN", "Ms.", "B-PERSON"),
            ("Jane", 2, "compound", "PROPN", "Jane", "I-PERSON"),
            ("Doe", 3, "nsubj", "PROPN", "Doe", "I-PERSON"),
            ("arrived", 3, "ROOT", "VERB", "arrive", "O"),
            (".", 3, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"jane doe": [0, 1, 0, 0]}
    assert data.heads == {"doe": [0, 1, 0, 0]}
    assert data.given_names == {"jane": [0, 1, 0, 0]}


def test_honorific_and_possessive_both_count():
    # "Sir Patel lost his keys ." -> one honorific credit plus one possessive credit
    doc = make_doc(
        [
            ("Sir", 1, "compound", "PROPN", "Sir", "B-PERSON"),
            ("Patel", 2, "nsubj", "PROPN", "Patel", "I-PERSON"),
            ("lost", 2, "ROOT", "VERB", "lose", "O"),
            ("his", 4, "poss", "PRON", "his", "O"),
            ("keys", 2, "dobj", "NOUN", "key", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"patel": [2, 0, 0, 0]}
    assert data.heads == {"patel": [2, 0, 0, 0]}


def test_honorific_not_followed_by_a_name_is_ignored():
    # "Miss you ."
    doc = make_doc(
        [
            ("Miss", 0, "ROOT", "VERB", "miss", "O"),
            ("you", 0, "dobj", "PRON", "you", "O"),
            (".", 0, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


# --- AC2: aggregation across documents --------------------------------------------------------------------------


def test_counts_accumulate_across_documents():
    docs = [mary_saw_herself(), mary_saw_herself(), john_smith_lost_his_keys()]
    data = extract_counts(docs)
    assert data.phrases == {"mary": [0, 2, 0, 0], "john smith": [1, 0, 0, 0]}
    assert data.heads == {"mary": [0, 2, 0, 0], "smith": [1, 0, 0, 0]}
    assert data.given_names == {"john": [1, 0, 0, 0]}


def test_extract_counts_accepts_any_iterable_and_handles_no_docs():
    assert_empty(extract_counts(iter([])))
    data = extract_counts(doc for doc in [mary_saw_herself()])
    assert data.heads == {"mary": [0, 1, 0, 0]}


def test_extraction_is_deterministic_across_document_order():
    docs = [mary_saw_herself(), john_smith_lost_his_keys(), the_noun_said_pronoun_left("doctor", "doctor", "he")]
    forward = extract_counts(docs).to_json_dict(1)
    backward = extract_counts(list(reversed(docs))).to_json_dict(1)
    assert forward == backward


# --- Review follow-ups: honorific false positives ----------------------------------------------------------------


def test_verb_miss_before_a_name_is_not_an_honorific():
    # "I miss John ." : "miss" is the main verb, not a title for John
    doc = make_doc(
        [
            ("I", 1, "nsubj", "PRON", "I", "O"),
            ("miss", 1, "ROOT", "VERB", "miss", "O"),
            ("John", 1, "dobj", "PROPN", "John", "B-PERSON"),
            (".", 1, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


def test_verb_miss_before_a_full_name_records_no_given_name():
    # "I miss John Smith ."
    doc = make_doc(
        [
            ("I", 1, "nsubj", "PRON", "I", "O"),
            ("miss", 1, "ROOT", "VERB", "miss", "O"),
            ("John", 3, "compound", "PROPN", "John", "B-PERSON"),
            ("Smith", 1, "dobj", "PROPN", "Smith", "I-PERSON"),
            (".", 1, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


def test_noun_miss_followed_by_an_unrelated_proper_noun_is_ignored():
    # "It was a near miss Monday ." : "Monday" attaches to the verb, not to "miss"
    doc = make_doc(
        [
            ("It", 1, "nsubj", "PRON", "it", "O"),
            ("was", 1, "ROOT", "AUX", "be", "O"),
            ("a", 4, "det", "DET", "a", "O"),
            ("near", 4, "amod", "ADJ", "near", "O"),
            ("miss", 1, "attr", "NOUN", "miss", "O"),
            ("Monday", 1, "npadvmod", "PROPN", "Monday", "O"),
            (".", 1, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


# --- Review follow-ups: dependency labels -----------------------------------------------------------------------


def test_reflexive_with_ud_obj_label():
    doc = make_doc(
        [
            ("Mary", 1, "nsubj", "PROPN", "Mary", "B-PERSON"),
            ("saw", 1, "ROOT", "VERB", "see", "O"),
            ("herself", 1, "obj", "PRON", "herself", "O"),
            (".", 1, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert extract_counts([doc]).phrases == {"mary": [0, 1, 0, 0]}


def test_possessive_with_ud_obj_label():
    # "The doctor lost her keys ."
    doc = make_doc(
        [
            ("The", 1, "det", "DET", "the", "O"),
            ("doctor", 2, "nsubj", "NOUN", "doctor", "O"),
            ("lost", 2, "ROOT", "VERB", "lose", "O"),
            ("her", 4, "poss", "PRON", "her", "O"),
            ("keys", 2, "obj", "NOUN", "key", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"doctor": [0, 1, 0, 0]}
    assert data.heads == {"doctor": [0, 1, 0, 0]}


def test_passive_subject_is_credited():
    # "The senator was told she won ." : nsubjpass subject, ccomp with a pronoun subject
    doc = make_doc(
        [
            ("The", 1, "det", "DET", "the", "O"),
            ("senator", 3, "nsubjpass", "NOUN", "senator", "O"),
            ("was", 3, "auxpass", "AUX", "be", "O"),
            ("told", 3, "ROOT", "VERB", "tell", "O"),
            ("she", 5, "nsubj", "PRON", "she", "O"),
            ("won", 3, "ccomp", "VERB", "win", "O"),
            (".", 3, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"senator": [0, 1, 0, 0]}
    assert data.heads == {"senator": [0, 1, 0, 0]}


# --- Review follow-ups: several paths on one verb and right-attached flat modifiers -------------------------------


def test_every_path_on_one_verb_is_counted():
    # "Mary told herself she would win ." : reflexive object plus a ccomp pronoun subject
    doc = make_doc(
        [
            ("Mary", 1, "nsubj", "PROPN", "Mary", "B-PERSON"),
            ("told", 1, "ROOT", "VERB", "tell", "O"),
            ("herself", 1, "dobj", "PRON", "herself", "O"),
            ("she", 5, "nsubj", "PRON", "she", "O"),
            ("would", 5, "aux", "AUX", "would", "O"),
            ("win", 1, "ccomp", "VERB", "win", "O"),
            (".", 1, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"mary": [0, 2, 0, 0]}
    assert data.heads == {"mary": [0, 2, 0, 0]}


def test_right_attached_flat_modifier_is_part_of_the_phrase():
    # UD style "Juan Carlos lost his keys ." : "Carlos" is a flat child to the right of "Juan"; no entities
    doc = make_doc(
        [
            ("Juan", 2, "nsubj", "PROPN", "Juan", "O"),
            ("Carlos", 0, "flat", "PROPN", "Carlos", "O"),
            ("lost", 2, "ROOT", "VERB", "lose", "O"),
            ("his", 4, "poss", "PRON", "his", "O"),
            ("keys", 2, "dobj", "NOUN", "key", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"juan carlos": [1, 0, 0, 0]}
    assert data.heads == {"juan": [1, 0, 0, 0]}


# --- Real-corpus follow-ups: coordinated subjects ---------------------------------------------------------------


def test_coordinated_subjects_with_possessive_are_not_credited():
    # "Agassi and Graf lost their match ." : "their" refers to the pair, not to either player
    doc = make_doc(
        [
            ("Agassi", 3, "nsubj", "PROPN", "Agassi", "B-PERSON"),
            ("and", 0, "cc", "CCONJ", "and", "O"),
            ("Graf", 0, "conj", "PROPN", "Graf", "B-PERSON"),
            ("lost", 3, "ROOT", "VERB", "lose", "O"),
            ("their", 5, "poss", "PRON", "their", "O"),
            ("match", 3, "dobj", "NOUN", "match", "O"),
            (".", 3, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


def test_coordinated_subjects_with_reflexive_are_not_credited():
    # "Mary and John saw themselves ."
    doc = make_doc(
        [
            ("Mary", 3, "nsubj", "PROPN", "Mary", "B-PERSON"),
            ("and", 0, "cc", "CCONJ", "and", "O"),
            ("John", 0, "conj", "PROPN", "John", "B-PERSON"),
            ("saw", 3, "ROOT", "VERB", "see", "O"),
            ("themselves", 3, "dobj", "PRON", "themselves", "O"),
            (".", 3, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


def test_coordinated_common_noun_subjects_with_subject_clause_are_not_credited():
    # "The doctor and the nurse said they left ."
    doc = make_doc(
        [
            ("The", 1, "det", "DET", "the", "O"),
            ("doctor", 5, "nsubj", "NOUN", "doctor", "O"),
            ("and", 1, "cc", "CCONJ", "and", "O"),
            ("the", 4, "det", "DET", "the", "O"),
            ("nurse", 1, "conj", "NOUN", "nurse", "O"),
            ("said", 5, "ROOT", "VERB", "say", "O"),
            ("they", 7, "nsubj", "PRON", "they", "O"),
            ("left", 5, "ccomp", "VERB", "leave", "O"),
            (".", 5, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


# --- Real-corpus follow-ups: pleonastic "it" in subject clauses -------------------------------------------------


def test_pleonastic_it_in_subject_clause_is_not_credited():
    # "Walter said it was late ." : "it" is pleonastic, so Walter must not be counted as neutral
    doc = make_doc(
        [
            ("Walter", 1, "nsubj", "PROPN", "Walter", "B-PERSON"),
            ("said", 1, "ROOT", "VERB", "say", "O"),
            ("it", 3, "nsubj", "PRON", "it", "O"),
            ("was", 1, "ccomp", "AUX", "be", "O"),
            ("late", 3, "acomp", "ADJ", "late", "O"),
            (".", 1, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


def test_plural_pronoun_in_subject_clause_is_still_credited():
    # "The company said they would grow ."
    doc = make_doc(
        [
            ("The", 1, "det", "DET", "the", "O"),
            ("company", 2, "nsubj", "NOUN", "company", "O"),
            ("said", 2, "ROOT", "VERB", "say", "O"),
            ("they", 5, "nsubj", "PRON", "they", "O"),
            ("would", 5, "aux", "AUX", "would", "O"),
            ("grow", 2, "ccomp", "VERB", "grow", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"company": [0, 0, 0, 1]}
    assert data.heads == {"company": [0, 0, 0, 1]}


# --- Real-corpus follow-ups: given-name hygiene -----------------------------------------------------------------


def person_lost_his_keys(name: list[tuple[str, str]]) -> Doc:
    """``<name tokens> lost his keys .`` with the whole name tagged PERSON; ``name`` is ``(word, pos)`` pairs."""
    last = len(name) - 1
    verb = len(name)
    tokens: list[Token] = [
        (word, last, "compound", pos, word, "B-PERSON" if i == 0 else "I-PERSON") for i, (word, pos) in enumerate(name)
    ]
    tokens[last] = (name[last][0], verb, "nsubj", name[last][1], name[last][0], "B-PERSON" if last == 0 else "I-PERSON")
    tokens += [
        ("lost", verb, "ROOT", "VERB", "lose", "O"),
        ("his", verb + 2, "poss", "PRON", "his", "O"),
        ("keys", verb, "dobj", "NOUN", "key", "O"),
        (".", verb, "punct", "PUNCT", ".", "O"),
    ]
    return make_doc(tokens)


@pytest.mark.parametrize(
    ("name", "phrase", "male"),
    [
        ([("J.", "PROPN"), ("Smith", "PROPN")], "j. smith", 1),
        ([("J", "PROPN"), ("Smith", "PROPN")], "j smith", 1),
        ([("A.J.", "PROPN"), ("Ayer", "PROPN")], "a.j. ayer", 1),
        # the honorific adds its own male credit on top of the possessive one
        ([("Mr.", "PROPN"), ("J.", "PROPN"), ("Smith", "PROPN")], "j. smith", 2),
    ],
    ids=["initial-with-period", "initial-without-period", "double-initial", "honorific-then-initial"],
)
def test_initials_are_not_given_names(name: list[tuple[str, str]], phrase: str, male: int):
    data = extract_counts([person_lost_his_keys(name)])
    assert data.given_names == {}
    assert data.phrases == {phrase: [male, 0, 0, 0]}
    assert data.heads == {name[-1][0].lower(): [male, 0, 0, 0]}


@pytest.mark.parametrize("particle", ["van", "de", "von", "al", "da", "del", "di", "du", "la", "le"])
def test_lowercase_name_particles_are_not_given_names(particle: str):
    data = extract_counts([person_lost_his_keys([(particle, "PROPN"), ("Gogh", "PROPN")])])
    assert data.given_names == {}
    assert data.phrases == {f"{particle} gogh": [1, 0, 0, 0]}
    assert data.heads == {"gogh": [1, 0, 0, 0]}


@pytest.mark.parametrize(
    "name",
    [
        [("acknowledging", "VERB"), ("Smith", "PROPN")],
        [("3", "NUM"), ("Smith", "PROPN")],
    ],
    ids=["lowercase-word", "number"],
)
def test_mis_tagged_first_tokens_are_not_given_names(name: list[tuple[str, str]]):
    data = extract_counts([person_lost_his_keys(name)])
    assert data.given_names == {}
    assert data.phrases == {f"{name[0][0].lower()} smith": [1, 0, 0, 0]}
    assert data.heads == {"smith": [1, 0, 0, 0]}


@pytest.mark.parametrize(
    ("name", "given"),
    [
        ([("Jean-Paul", "PROPN"), ("Sartre", "PROPN")], "jean-paul"),
        ([("D'Arcy", "PROPN"), ("Smith", "PROPN")], "d'arcy"),
        ([("Jane", "PROPN"), ("van", "PROPN"), ("Doe", "PROPN")], "jane"),
    ],
    ids=["hyphenated", "apostrophe", "particle-after-given-name"],
)
def test_hyphenated_and_apostrophe_given_names_are_kept(name: list[tuple[str, str]], given: str):
    data = extract_counts([person_lost_his_keys(name)])
    assert data.given_names == {given: [1, 0, 0, 0]}


# --- Story 118: noble honorifics and proper-noun given names ----------------------------------------------------


def person_lost_pronoun_keys(name: list[tuple[str, str]], pronoun: str, *, tagged: int = 0) -> Doc:
    """``<name tokens> lost <pronoun> keys .``; ``name`` is ``(word, pos)`` pairs, each a compound of the last token.

    The first ``tagged`` name tokens are left outside the PERSON span, so an honorific can sit before the entity.
    """
    last = len(name) - 1
    verb = len(name)
    tokens: list[Token] = []
    for i, (word, pos) in enumerate(name):
        ent = "O" if i < tagged else ("B-PERSON" if i == tagged else "I-PERSON")
        head, dep = (verb, "nsubj") if i == last else (last, "compound")
        tokens.append((word, head, dep, pos, word, ent))
    tokens += [
        ("lost", verb, "ROOT", "VERB", "lose", "O"),
        (pronoun, verb + 2, "poss", "PRON", pronoun, "O"),
        ("keys", verb, "dobj", "NOUN", "key", "O"),
        (".", verb, "punct", "PUNCT", ".", "O"),
    ]
    return make_doc(tokens)


# AC1: Lady, Dame, and Lord credit the name they precede, case-insensitively


def test_lady_byron_had_her_daughter_watched_credits_byron_female_twice():
    # "Lady Byron had her daughter watched ." -> one honorific credit plus one possessive credit
    doc = make_doc(
        [
            ("Lady", 1, "compound", "PROPN", "Lady", "B-PERSON"),
            ("Byron", 2, "nsubj", "PROPN", "Byron", "I-PERSON"),
            ("had", 2, "ROOT", "VERB", "have", "O"),
            ("her", 4, "poss", "PRON", "her", "O"),
            ("daughter", 2, "dobj", "NOUN", "daughter", "O"),
            ("watched", 2, "ccomp", "VERB", "watch", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"byron": [0, 2, 0, 0]}
    assert data.heads == {"byron": [0, 2, 0, 0]}
    assert data.given_names == {}


@pytest.mark.parametrize(
    ("honorific", "pronoun", "counts"),
    [
        ("Lady", "her", [0, 2, 0, 0]),
        ("Dame", "her", [0, 2, 0, 0]),
        ("Lord", "his", [2, 0, 0, 0]),
        ("LADY", "her", [0, 2, 0, 0]),
        ("dame", "her", [0, 2, 0, 0]),
        ("lord", "his", [2, 0, 0, 0]),
        ("LoRd", "his", [2, 0, 0, 0]),
    ],
)
def test_noble_honorific_and_possessive_both_count(honorific: str, pronoun: str, counts: list[int]):
    # "<Honorific> Byron lost <pronoun> keys ."
    data = extract_counts([person_lost_pronoun_keys([(honorific, "PROPN"), ("Byron", "PROPN")], pronoun)])
    assert data.phrases == {"byron": counts}
    assert data.heads == {"byron": counts}
    assert data.given_names == {}


@pytest.mark.parametrize(
    ("honorific", "counts"),
    [("Lady", [0, 1, 0, 0]), ("Dame", [0, 1, 0, 0]), ("Lord", [1, 0, 0, 0])],
)
def test_noble_honorific_alone_credits_the_name(honorific: str, counts: list[int]):
    # "Dame Edna sang ." has no pronoun path, so the honorific is the only credit
    doc = make_doc(
        [
            (honorific, 1, "compound", "PROPN", honorific, "B-PERSON"),
            ("Edna", 2, "nsubj", "PROPN", "Edna", "I-PERSON"),
            ("sang", 2, "ROOT", "VERB", "sing", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"edna": counts}
    assert data.heads == {"edna": counts}
    assert data.given_names == {}


def test_noun_lady_not_modifying_the_following_proper_noun_is_ignored():
    # "She met a lady Tuesday ." : "Tuesday" attaches to the verb, not to "lady"
    doc = make_doc(
        [
            ("She", 1, "nsubj", "PRON", "she", "O"),
            ("met", 1, "ROOT", "VERB", "meet", "O"),
            ("a", 3, "det", "DET", "a", "O"),
            ("lady", 1, "dobj", "NOUN", "lady", "O"),
            ("Tuesday", 1, "npadvmod", "PROPN", "Tuesday", "O"),
            (".", 1, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


# AC2: a leading Lady, Dame, or Lord is stripped from phrase keys and given-name splitting


def test_lady_ada_lovelace_yields_phrase_and_given_name_without_the_title():
    # "Lady Ada Lovelace lost her keys ." with the title inside the PERSON span
    doc = person_lost_pronoun_keys([("Lady", "PROPN"), ("Ada", "PROPN"), ("Lovelace", "PROPN")], "her")
    data = extract_counts([doc])
    assert data.phrases == {"ada lovelace": [0, 2, 0, 0]}
    assert data.heads == {"lovelace": [0, 2, 0, 0]}
    assert data.given_names == {"ada": [0, 2, 0, 0]}


def test_lady_outside_the_person_span_still_credits_the_full_name():
    # "Lady Ada Lovelace lost her keys ." with only "Ada Lovelace" tagged PERSON
    doc = person_lost_pronoun_keys([("Lady", "PROPN"), ("Ada", "PROPN"), ("Lovelace", "PROPN")], "her", tagged=1)
    data = extract_counts([doc])
    assert data.phrases == {"ada lovelace": [0, 2, 0, 0]}
    assert data.heads == {"lovelace": [0, 2, 0, 0]}
    assert data.given_names == {"ada": [0, 2, 0, 0]}


@pytest.mark.parametrize(
    ("honorific", "pronoun", "counts"),
    [("Lady", "her", [0, 2, 0, 0]), ("Dame", "her", [0, 2, 0, 0]), ("Lord", "his", [2, 0, 0, 0])],
)
def test_title_and_surname_yields_no_given_name(honorific: str, pronoun: str, counts: list[int]):
    data = extract_counts([person_lost_pronoun_keys([(honorific, "PROPN"), ("Byron", "PROPN")], pronoun)])
    assert data.given_names == {}
    keys = [*data.phrases, *data.given_names]
    assert not any(honorific.lower() in key.split() for key in keys)
    assert data.phrases == {"byron": counts}


def test_noble_honorific_is_stripped_from_phrase_without_person_entity():
    # "Lord Byron lost his keys ." with no entities: the phrase comes from the compound modifiers, and (story 119)
    # the honorific gives no credit to a name outside a PERSON span, so only the possessive credit remains
    doc = make_doc(
        [
            ("Lord", 1, "compound", "PROPN", "Lord", "O"),
            ("Byron", 2, "nsubj", "PROPN", "Byron", "O"),
            ("lost", 2, "ROOT", "VERB", "lose", "O"),
            ("his", 4, "poss", "PRON", "his", "O"),
            ("keys", 2, "dobj", "NOUN", "key", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"byron": [1, 0, 0, 0]}
    assert data.heads == {"byron": [1, 0, 0, 0]}
    assert data.given_names == {}


# AC3: a given name is recorded only when the first name token (after any honorific) is tagged PROPN


@pytest.mark.parametrize(
    ("first", "pos"),
    [("Acknowledging", "VERB"), ("Captain", "NOUN"), ("Young", "ADJ")],
    ids=["capitalized-verb", "capitalized-noun", "capitalized-adjective"],
)
def test_capitalized_non_proper_noun_first_token_is_not_a_given_name(first: str, pos: str):
    # "Acknowledging Aristotle lost his keys ." with the whole span mis-tagged PERSON
    data = extract_counts([person_lost_pronoun_keys([(first, pos), ("Aristotle", "PROPN")], "his")])
    assert data.given_names == {}
    assert data.phrases == {f"{first.lower()} aristotle": [1, 0, 0, 0]}
    assert data.heads == {"aristotle": [1, 0, 0, 0]}


def test_non_proper_noun_after_an_honorific_is_not_a_given_name():
    # "Mr. Captain Smith lost his keys ." : after stripping "Mr." the first token is a NOUN
    doc = person_lost_pronoun_keys([("Mr.", "PROPN"), ("Captain", "NOUN"), ("Smith", "PROPN")], "his")
    data = extract_counts([doc])
    # "Mr." gives no honorific credit because the following token is not a proper noun
    assert data.given_names == {}
    assert data.phrases == {"captain smith": [1, 0, 0, 0]}
    assert data.heads == {"smith": [1, 0, 0, 0]}


# Review follow-ups: titles used as common nouns, non-PROPN titles, and non-title "Lord"


@pytest.mark.parametrize(
    ("title", "pronoun", "counts"),
    [("lady", "her", [0, 1, 0, 0]), ("dame", "her", [0, 1, 0, 0]), ("lord", "his", [1, 0, 0, 0])],
)
def test_standalone_title_common_noun_keeps_its_possessive_phrase(title: str, pronoun: str, counts: list[int]):
    # "The lady lost her keys ." : the title is the whole noun phrase, so there is nothing to strip
    doc = make_doc(
        [
            ("The", 1, "det", "DET", "the", "O"),
            (title, 2, "nsubj", "NOUN", title, "O"),
            ("lost", 2, "ROOT", "VERB", "lose", "O"),
            (pronoun, 4, "poss", "PRON", pronoun, "O"),
            ("keys", 2, "dobj", "NOUN", "key", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {title: counts}
    assert data.heads == {title: counts}
    assert data.given_names == {}


def test_standalone_title_common_noun_keeps_its_subject_clause_phrase():
    # "The lord said he left ."
    data = extract_counts([the_noun_said_pronoun_left("lord", "lord", "he")])
    assert data.phrases == {"lord": [1, 0, 0, 0]}
    assert data.heads == {"lord": [1, 0, 0, 0]}
    assert data.given_names == {}


def test_title_tagged_noun_before_a_full_name_is_still_an_honorific():
    # "Lady Ada Lovelace lost her keys ." with "Lady" tagged NOUN and all three tokens in the PERSON span
    doc = person_lost_pronoun_keys([("Lady", "NOUN"), ("Ada", "PROPN"), ("Lovelace", "PROPN")], "her")
    data = extract_counts([doc])
    assert data.phrases == {"ada lovelace": [0, 2, 0, 0]}
    assert data.heads == {"lovelace": [0, 2, 0, 0]}
    assert data.given_names == {"ada": [0, 2, 0, 0]}


def test_lord_heading_a_prepositional_title_is_not_an_honorific():
    # "Lord of the Rings sold well ." : "Lord" is the subject, not a modifier of a following name
    doc = make_doc(
        [
            ("Lord", 4, "nsubj", "PROPN", "Lord", "O"),
            ("of", 0, "prep", "ADP", "of", "O"),
            ("the", 3, "det", "DET", "the", "O"),
            ("Rings", 1, "pobj", "PROPN", "Rings", "O"),
            ("sold", 4, "ROOT", "VERB", "sell", "O"),
            ("well", 4, "advmod", "ADV", "well", "O"),
            (".", 4, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


def test_possessive_lord_before_a_noun_is_not_an_honorific():
    # "The Lord 's Prayer was read ." : "Lord" is a possessor, so "Prayer" gets no honorific credit
    doc = make_doc(
        [
            ("The", 1, "det", "DET", "the", "O"),
            ("Lord", 3, "poss", "PROPN", "Lord", "O"),
            ("'s", 1, "case", "PART", "'s", "O"),
            ("Prayer", 5, "nsubjpass", "PROPN", "Prayer", "O"),
            ("was", 5, "auxpass", "AUX", "be", "O"),
            ("read", 5, "ROOT", "VERB", "read", "O"),
            (".", 5, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


# --- Story 119: honorifics credit only names inside PERSON entities ---------------------------------------------


def name_did(name: list[tuple[str, int, str, str]], verb: str, lemma: str) -> Doc:
    """``<name tokens> <verb> .``; ``name`` is ``(word, head, dep, ent)`` tuples, all tagged PROPN."""
    tokens: list[Token] = [(word, head, dep, "PROPN", word, ent) for word, head, dep, ent in name]
    root = len(name)
    tokens += [(verb, root, "ROOT", "VERB", lemma, "O"), (".", root, "punct", "PUNCT", ".", "O")]
    return make_doc(tokens)


# AC1: the credited name token must be inside a PERSON span; the honorific itself may be inside or outside it


def test_lady_outside_a_single_token_person_span_credits_the_name():
    # "Lady Byron arrived ." with only "Byron" tagged PERSON
    doc = name_did([("Lady", 1, "compound", "O"), ("Byron", 2, "nsubj", "B-PERSON")], "arrived", "arrive")
    data = extract_counts([doc])
    assert data.phrases == {"byron": [0, 1, 0, 0]}
    assert data.heads == {"byron": [0, 1, 0, 0]}
    assert data.given_names == {}


def test_person_span_covering_only_the_name_head_still_gets_honorific_credit():
    # "Lord Alfred Tennyson sang ." with only "Tennyson" (the credited head) tagged PERSON
    doc = name_did(
        [("Lord", 2, "compound", "O"), ("Alfred", 2, "compound", "O"), ("Tennyson", 3, "nsubj", "B-PERSON")],
        "sang",
        "sing",
    )
    data = extract_counts([doc])
    assert data.phrases == {"tennyson": [1, 0, 0, 0]}
    assert data.heads == {"tennyson": [1, 0, 0, 0]}
    assert data.given_names == {}


def test_person_span_covering_only_a_non_head_name_token_gets_no_honorific_credit():
    # "Lord Alfred Tennyson sang ." with only "Alfred" tagged PERSON: the credited head "Tennyson" is outside it
    doc = name_did(
        [("Lord", 2, "compound", "O"), ("Alfred", 2, "compound", "B-PERSON"), ("Tennyson", 3, "nsubj", "O")],
        "sang",
        "sing",
    )
    assert_empty(extract_counts([doc]))


def test_honorific_inside_person_span_but_name_outside_gets_no_credit():
    # "Lord Mayor arrived ." with only "Lord" tagged PERSON: the credited "Mayor" is not a person
    doc = name_did([("Lord", 1, "compound", "B-PERSON"), ("Mayor", 2, "nsubj", "O")], "arrived", "arrive")
    assert_empty(extract_counts([doc]))


# AC2: titles inside office, place, and building names receive no honorific credit


def test_lord_mayor_without_entities_gets_no_honorific_credit():
    # "Lord Mayor arrived ."
    doc = name_did([("Lord", 1, "compound", "O"), ("Mayor", 2, "nsubj", "O")], "arrived", "arrive")
    assert_empty(extract_counts([doc]))


@pytest.mark.parametrize("label", ["GPE", "LOC"])
def test_lord_howe_island_place_gets_no_honorific_credit(label: str):
    # "Lord Howe Island lies east ." with the whole name tagged as a place
    doc = make_doc(
        [
            ("Lord", 2, "compound", "PROPN", "Lord", f"B-{label}"),
            ("Howe", 2, "compound", "PROPN", "Howe", f"I-{label}"),
            ("Island", 3, "nsubj", "PROPN", "Island", f"I-{label}"),
            ("lies", 3, "ROOT", "VERB", "lie", "O"),
            ("east", 3, "advmod", "ADV", "east", "O"),
            (".", 3, "punct", "PUNCT", ".", "O"),
        ]
    )
    assert_empty(extract_counts([doc]))


def test_notre_dame_cathedral_facility_gets_no_honorific_credit():
    # "Notre Dame Cathedral burned ." with the whole name tagged FAC; "Dame" modifies "Cathedral"
    doc = name_did(
        [("Notre", 2, "compound", "B-FAC"), ("Dame", 2, "compound", "I-FAC"), ("Cathedral", 3, "nsubj", "I-FAC")],
        "burned",
        "burn",
    )
    assert_empty(extract_counts([doc]))


@pytest.mark.parametrize("label", ["FAC", "ORG"])
def test_lady_chapel_building_or_organization_gets_no_honorific_credit(label: str):
    # "Lady Chapel opened ." with the whole name tagged FAC or ORG
    doc = name_did([("Lady", 1, "compound", f"B-{label}"), ("Chapel", 2, "nsubj", f"I-{label}")], "opened", "open")
    assert_empty(extract_counts([doc]))


@pytest.mark.parametrize("label", ["ORG", "FAC", "GPE", "LOC"])
def test_honorific_before_a_non_person_entity_name_gets_no_credit(label: str):
    # "Lord Mayor arrived ." with only "Mayor" tagged as a non-person entity
    doc = name_did([("Lord", 1, "compound", "O"), ("Mayor", 2, "nsubj", f"B-{label}")], "arrived", "arrive")
    assert_empty(extract_counts([doc]))


# AC3: dependency-path credits are unchanged, and leading honorifics are still stripped from phrase keys


def test_lord_mayor_said_he_would_resign_credits_mayor_once_from_the_subject_clause():
    # "The Lord Mayor said he would resign ." with no entities: only the subject-clause path counts
    doc = make_doc(
        [
            ("The", 2, "det", "DET", "the", "O"),
            ("Lord", 2, "compound", "PROPN", "Lord", "O"),
            ("Mayor", 3, "nsubj", "PROPN", "mayor", "O"),
            ("said", 3, "ROOT", "VERB", "say", "O"),
            ("he", 6, "nsubj", "PRON", "he", "O"),
            ("would", 6, "aux", "AUX", "would", "O"),
            ("resign", 3, "ccomp", "VERB", "resign", "O"),
            (".", 3, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"mayor": [1, 0, 0, 0]}
    assert data.heads == {"mayor": [1, 0, 0, 0]}
    assert data.given_names == {}


@pytest.mark.parametrize("label", ["ORG", "GPE"])
def test_lady_chapel_possessive_path_still_credits_with_honorific_stripped(label: str):
    # "Lady Chapel lost its roof ." tagged as a non-person entity: one neutral path credit, "lady" stripped
    doc = make_doc(
        [
            ("Lady", 1, "compound", "PROPN", "Lady", f"B-{label}"),
            ("Chapel", 2, "nsubj", "PROPN", "Chapel", f"I-{label}"),
            ("lost", 2, "ROOT", "VERB", "lose", "O"),
            ("its", 4, "poss", "PRON", "its", "O"),
            ("roof", 2, "dobj", "NOUN", "roof", "O"),
            (".", 2, "punct", "PUNCT", ".", "O"),
        ]
    )
    data = extract_counts([doc])
    assert data.phrases == {"chapel": [0, 0, 1, 0]}
    assert data.heads == {"chapel": [0, 0, 1, 0]}
    assert data.given_names == {}


# AC4: a name with no entity annotation at all receives no honorific credit


@pytest.mark.parametrize("honorific", ["Mr.", "Mrs", "Lady", "Sir"])
def test_honorific_before_an_untagged_name_gets_no_credit(honorific: str):
    # "Mr. Patel arrived ." with no entities
    doc = name_did([(honorific, 1, "compound", "O"), ("Patel", 2, "nsubj", "O")], "arrived", "arrive")
    assert_empty(extract_counts([doc]))
