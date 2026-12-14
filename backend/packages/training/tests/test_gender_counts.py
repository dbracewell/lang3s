"""Story 108: the GenderData container that stores, merges, filters, and serializes gender counts.

AC2 (deterministic merging across sources), AC5 (min-count filtering and sorted, versioned JSON).
"""

import copy

import pytest

from lang3s.training.coref.gender_counts import (
    COUNT_ORDER,
    GIVEN_NAMES,
    HEADS,
    PHRASES,
    PRONOUN_SLOTS,
    SCHEMA_VERSION,
    GenderData,
)


def _sample_a() -> GenderData:
    data = GenderData()
    data.add(HEADS, "doctor", 0)
    data.add(HEADS, "doctor", 1, 2)
    data.add(PHRASES, "john smith", 0, 3)
    data.add(GIVEN_NAMES, "john", 0, 3)
    return data


def _sample_b() -> GenderData:
    data = GenderData()
    data.add(HEADS, "doctor", 1, 5)
    data.add(HEADS, "company", 2, 4)
    data.add(GIVEN_NAMES, "mary", 1, 7)
    return data


def test_constants_match_the_design():
    assert COUNT_ORDER == ("male", "female", "neutral", "plural")
    assert SCHEMA_VERSION == 1
    assert (PHRASES, HEADS, GIVEN_NAMES) == ("phrases", "heads", "given_names")


def test_pronoun_slots_cover_every_gender_and_number():
    expected = {
        0: ["he", "him", "his", "himself"],
        1: ["she", "her", "hers", "herself"],
        2: ["it", "its", "itself"],
        3: ["they", "them", "their", "theirs", "themselves"],
    }
    for slot, pronouns in expected.items():
        for pronoun in pronouns:
            assert PRONOUN_SLOTS[pronoun] == slot, pronoun


def test_new_gender_data_is_empty():
    data = GenderData()
    assert data.phrases == {}
    assert data.heads == {}
    assert data.given_names == {}


def test_add_creates_four_slot_counts_and_accumulates():
    data = GenderData()
    data.add(HEADS, "doctor", 1)
    data.add(HEADS, "doctor", 1)
    data.add(HEADS, "doctor", 0, 5)
    assert data.heads == {"doctor": [5, 2, 0, 0]}
    data.add(PHRASES, "the board", 3, 2)
    assert data.phrases == {"the board": [0, 0, 0, 2]}
    data.add(GIVEN_NAMES, "mary", 1, 4)
    assert data.given_names == {"mary": [0, 4, 0, 0]}


def test_merge_sums_counts_element_wise_per_section():
    merged = _sample_a().merge(_sample_b())
    assert merged.heads == {"doctor": [1, 7, 0, 0], "company": [0, 0, 4, 0]}
    assert merged.phrases == {"john smith": [3, 0, 0, 0]}
    assert merged.given_names == {"john": [3, 0, 0, 0], "mary": [0, 7, 0, 0]}


def test_merge_returns_new_object_and_leaves_inputs_unchanged():
    a, b = _sample_a(), _sample_b()
    a_before = (copy.deepcopy(a.phrases), copy.deepcopy(a.heads), copy.deepcopy(a.given_names))
    b_before = (copy.deepcopy(b.phrases), copy.deepcopy(b.heads), copy.deepcopy(b.given_names))
    merged = a.merge(b)
    assert merged is not a and merged is not b
    merged.add(HEADS, "doctor", 0, 100)
    assert (a.phrases, a.heads, a.given_names) == a_before
    assert (b.phrases, b.heads, b.given_names) == b_before


def test_merge_is_independent_of_order():
    ab = _sample_a().merge(_sample_b())
    ba = _sample_b().merge(_sample_a())
    assert ab.to_json_dict(1) == ba.to_json_dict(1)


def test_filter_min_count_drops_entries_whose_total_is_below_n():
    data = GenderData()
    data.add(HEADS, "rare", 0, 2)  # total 2
    data.add(HEADS, "edge", 0, 2)
    data.add(HEADS, "edge", 1, 1)  # total 3, exactly n
    data.add(PHRASES, "common", 3, 10)
    data.add(GIVEN_NAMES, "zoe", 1, 1)
    filtered = data.filter_min_count(3)
    assert filtered.heads == {"edge": [2, 1, 0, 0]}
    assert filtered.phrases == {"common": [0, 0, 0, 10]}
    assert filtered.given_names == {}


def test_filter_min_count_does_not_mutate_the_original():
    data = _sample_a()
    data.filter_min_count(100)
    assert data.heads == {"doctor": [1, 2, 0, 0]}


def test_to_json_dict_has_schema_metadata_and_all_sections():
    payload = _sample_a().to_json_dict(1)
    assert payload["schema_version"] == 1
    assert payload["count_order"] == ["male", "female", "neutral", "plural"]
    assert payload["min_count"] == 1
    assert payload["phrases"] == {"john smith": [3, 0, 0, 0]}
    assert payload["heads"] == {"doctor": [1, 2, 0, 0]}
    assert payload["given_names"] == {"john": [3, 0, 0, 0]}


def test_to_json_dict_records_the_min_count():
    assert _sample_a().to_json_dict(3)["min_count"] == 3


def test_to_json_dict_sorts_section_keys():
    data = GenderData()
    for key in ["zebra", "apple", "mango"]:
        data.add(HEADS, key, 2)
    payload = data.to_json_dict(1)
    assert list(payload["heads"]) == ["apple", "mango", "zebra"]


# --- Review follow-ups ------------------------------------------------------------------------------------------


def test_add_rejects_negative_amounts():
    data = GenderData()
    with pytest.raises(ValueError):
        data.add(HEADS, "doctor", 0, -1)
    assert data.heads.get("doctor", [0, 0, 0, 0]) == [0, 0, 0, 0]


def test_update_adds_counts_in_place_and_leaves_other_unchanged():
    target, other = _sample_a(), _sample_b()
    other_before = (copy.deepcopy(other.phrases), copy.deepcopy(other.heads), copy.deepcopy(other.given_names))
    assert target.update(other) is None
    assert target.heads == {"doctor": [1, 7, 0, 0], "company": [0, 0, 4, 0]}
    assert target.phrases == {"john smith": [3, 0, 0, 0]}
    assert target.given_names == {"john": [3, 0, 0, 0], "mary": [0, 7, 0, 0]}
    assert (other.phrases, other.heads, other.given_names) == other_before
    # The target must not share count lists with other
    target.add(HEADS, "company", 2, 10)
    assert other.heads["company"] == [0, 0, 4, 0]


def test_update_matches_merge():
    in_place = _sample_a()
    in_place.update(_sample_b())
    assert in_place.to_json_dict(1) == _sample_a().merge(_sample_b()).to_json_dict(1)
