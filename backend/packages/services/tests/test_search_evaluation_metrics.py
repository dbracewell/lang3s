"""Story 205-search-relevance-check: the pure parts of the search measurement (criteria 3, 4 and 6)."""

import numpy as np
import pytest

from lang3s.services.evaluation.metrics import kept_share, ndcg, rank_passages, recall
from lang3s.services.evaluation.questions import short_question
from lang3s.services.evaluation.text import split_sentences

FILLER = [f"filler-{n}" for n in range(20)]


@pytest.mark.parametrize(
    ("ranking", "relevant", "k", "expected"),
    [
        pytest.param(["a", "b", "x"], {"a", "b"}, 10, 1.0, id="best order"),
        pytest.param([], {"a"}, 10, 0.0, id="nothing found"),
        # The discounts of ranks 1 to 4 are 1, 0.63093, 0.5 and 0.43068.
        # (0.63093 + 0.43068) / (1 + 0.63093 + 0.5)
        pytest.param(["x", "a", "y", "b"], {"a", "b", "c"}, 10, 0.49819, id="ranks 2 and 4, one missed"),
        # 0.63093 / (1 + 0.63093), because only two relevant passages fit in the first two ranks
        pytest.param(["x", "a", "y", "b"], {"a", "b", "c"}, 2, 0.38685, id="cut at 2"),
        # 1 / log2(11)
        pytest.param([*FILLER[:9], "a"], {"a"}, 10, 0.28906, id="rank 10 counts"),
        pytest.param([*FILLER[:10], "a"], {"a"}, 10, 0.0, id="rank 11 does not"),
    ],
)
def test_ndcg(ranking: list[str], relevant: set[str], k: int, expected: float):
    assert ndcg(ranking, relevant, k) == pytest.approx(expected, abs=1e-5)


@pytest.mark.parametrize(
    ("ranking", "k", "expected"),
    [
        pytest.param(["x", "a", "y", "b"], 100, 2 / 3, id="two of three"),
        pytest.param(["x", "a", "y", "b"], 3, 1 / 3, id="cut at 3"),
        pytest.param(["c", "b", "a"], 3, 1.0, id="all, in any order"),
        pytest.param([], 100, 0.0, id="nothing found"),
    ],
)
def test_recall(ranking: list[str], k: int, expected: float):
    assert recall(ranking, {"a", "b", "c"}, k) == pytest.approx(expected)


def test_rank_passages_puts_each_passage_at_its_best_sentence():
    assert rank_passages(iter(["b", "a", "b", "c", "a", "b"])) == ["b", "a", "c"]


@pytest.mark.parametrize(("minimum", "expected"), [(0.25, 1.0), (0.5, 0.75), (0.6, 0.25), (0.9, 0.0)])
def test_kept_share_includes_the_minimum_itself(minimum: float, expected: float):
    assert kept_share(np.array([0.5, 0.75, 0.25, 0.5]), minimum) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("text", "sentences"),
    [
        ("It rains. Is it cold? Yes!  Very", ["It rains.", "Is it cold?", "Yes!", "Very"]),
        ("Pi is 3.14 here", ["Pi is 3.14 here"]),
        ("A title\n\nA line\n", ["A title", "A line"]),
        ("川は長い。本当ですか？はい！終わり", ["川は長い。", "本当ですか？", "はい！", "終わり"]),
        ("「行く。」と言った。彼は帰った。", ["「行く。」と言った。", "彼は帰った。"]),
        (" \n ", []),
    ],
)
def test_split_sentences(text: str, sentences: list[str]):
    assert split_sentences(text) == sentences


@pytest.mark.parametrize(
    ("language", "question", "short"),
    [
        ("en", "Is Creole a pidgin of French?", "creole a pidgin of french"),
        ("en", "What percentage of the Earth's atmosphere is oxygen?", "percentage of the earth atmosphere is oxygen"),
        ("en", "When did Marxism develop?", "marxism develop"),
        (
            "en",
            "What was the first film directed by Andrei Tarkovsky?",
            "the first film directed by andrei tarkovsky",
        ),
        ("en", "How many people live in Berlin?", "people live in berlin"),
        # A form of be stays when it does not follow the question word, and "show" is not "how".
        ("en", "In what year was the show cancelled?", "in year was the show cancelled"),
        ("en", "Who is who?", "who is who"),
        ("es", "¿Cuál es el origen del rap?", "el origen del rap"),
        (
            "es",
            "¿En qué se diferencian al Qaeda, el Talibán y el Estado Islámico?",
            "se diferencian al qaeda el talibán y el estado islámico",
        ),
        (
            "es",
            "¿Cuántas nuevas especies de animales se descubrieron en América del Sur en 2021?",
            "nuevas especies de animales se descubrieron en américa del sur en 2021",
        ),
        ("es", "¿Por qué es azul el cielo?", "azul el cielo"),
        # Without an accent, "que" is not a question word.
        ("es", "¿Quién fue el primer hombre que pisó la Luna?", "el primer hombre que pisó la luna"),
        ("es", "¿Qué?", "qué"),
        ("ja", "森上亜希子の出身はどこ", "森上亜希子の出身"),
        ("ja", "相模原線が開通したのはいつ", "相模原線が開通した"),
        ("ja", "日本テレビ系列『ZIP!』の初代の司会は誰ですか？", "日本テレビ系列 zip の初代の司会"),
        ("ja", "富士山は何ですか", "富士山"),
        ("ja", "いつ東京タワーは完成した", "東京タワーは完成した"),
        ("ja", "何ですか？", "何ですか"),
    ],
)
def test_short_question(language: str, question: str, short: str):
    assert short_question(question, language) == short
