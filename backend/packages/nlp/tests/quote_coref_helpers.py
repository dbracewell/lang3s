"""Shared cluster-membership assertion helpers for quote-coref tests."""

from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import Document, Metadata, TextAnnotation

PRONOUNS = frozenset(
    {
        *("i", "me", "my", "mine", "myself", "we", "us", "our", "ours", "ourselves"),
        *("you", "your", "yours", "yourself", "yourselves"),
        *("he", "him", "his", "himself", "she", "her", "hers", "herself", "it", "its", "itself"),
        *("they", "them", "their", "theirs", "themselves"),
    }
)


def indices(doc: Document, content: str) -> list[int]:
    """Index of every token whose content equals ``content``, in document order."""
    return [idx for idx, tok in enumerate(doc.text.tokens) if tok.content == content]


def token_index(doc: Document, pronoun: int | str) -> int:
    """``pronoun`` when it is a token index, else the index of the only token whose content is ``pronoun``."""
    if isinstance(pronoun, int):
        return pronoun
    found = indices(doc, pronoun)
    assert len(found) == 1, f"expected exactly one token {pronoun!r}, found {len(found)}"
    return found[0]


def cluster_ids(doc: Document) -> set[str]:
    return {coref_id for entity in doc.text.entities if (coref_id := entity.get(Metadata.COREF))}


def members(doc: Document, cluster_id: str) -> list[TextAnnotation]:
    return sorted(
        (e for e in doc.text.entities if e.id == cluster_id or e.get(Metadata.COREF) == cluster_id),
        key=lambda e: (e.start, e.end),
    )


def cluster_of(doc: Document, idx: int) -> str | None:
    stamp = doc.text.tokens[idx].get(Metadata.COREF)
    if stamp:
        return stamp
    ids = cluster_ids(doc)
    for entity in doc.text.entities:
        if (entity.start, entity.end) == (idx, idx + 1):
            if entity.get(Metadata.COREF):
                return entity.get(Metadata.COREF)
            if entity.id in ids:
                return entity.id
    return None


def clusters_starting_at(doc: Document, idx: int) -> set[str]:
    ids = cluster_ids(doc)
    found = {stamp} if (stamp := doc.text.tokens[idx].get(Metadata.COREF)) else set()
    for entity in doc.text.entities:
        if entity.start != idx:
            continue
        if entity.get(Metadata.COREF):
            found.add(entity.get(Metadata.COREF))
        elif entity.id in ids:
            found.add(entity.id)
    return found


def describe(doc: Document) -> str:
    clusters = [
        "[" + ", ".join(f"{e.start}:{e.content!r}" for e in members(doc, cluster_id)) + "]"
        for cluster_id in sorted(cluster_ids(doc))
    ]
    return "; ".join(clusters) or "no clusters"


def shares_cluster(doc: Document, idx: int, antecedent: int | str) -> bool:
    cluster_id = cluster_of(doc, idx)
    if cluster_id is None:
        return False
    if isinstance(antecedent, int):
        return cluster_id in clusters_starting_at(doc, antecedent)
    return any(e.content.upper() == antecedent for e in members(doc, cluster_id))


def assert_in_cluster_with(doc: Document, pronoun: int | str, antecedent: int | str) -> None:
    idx = token_index(doc, pronoun)
    assert shares_cluster(doc, idx, antecedent), (
        f"token {idx} {doc.text.tokens[idx].content!r} is not in a cluster with {antecedent!r}; clusters: "
        f"{describe(doc)}"
    )


def assert_not_in_cluster_with(doc: Document, pronoun: int | str, antecedent: int | str) -> None:
    idx = token_index(doc, pronoun)
    assert not shares_cluster(doc, idx, antecedent), (
        f"token {idx} {doc.text.tokens[idx].content!r} is in a cluster with {antecedent!r}; clusters: {describe(doc)}"
    )


def assert_unresolved(doc: Document, pronoun: int | str) -> None:
    idx = token_index(doc, pronoun)
    cluster_id = cluster_of(doc, idx)
    if cluster_id is None:
        return
    antecedents = [
        e
        for e in members(doc, cluster_id)
        if not (e.start <= idx < e.end) and (e.start < idx or e.content.lower() not in PRONOUNS)
    ]
    assert not antecedents, (
        f"token {idx} {doc.text.tokens[idx].content!r} is resolved to "
        f"{[(e.start, e.content) for e in antecedents]}; clusters: {describe(doc)}"
    )


def parsed_doc(text: str) -> Document:
    doc = Document.create_text_document(
        document_id="doc1",
        document_title="Test Document",
        text_content=text,
        document_metadata={"language": "en"},
    )
    core_nlp("en", [doc])
    return doc


def coref_doc(text: str, expected_tokens: dict[int, str] | None = None) -> Document:
    doc = parsed_doc(text)
    tokens = doc.text.tokens
    for idx, content in (expected_tokens or {}).items():
        assert idx < len(tokens), f"token index {idx} out of range for {text!r}"
        assert tokens[idx].content == content, f"token {idx} is {tokens[idx].content!r}, expected {content!r}"
    HybridCorefPipeline().run(doc)
    return doc
