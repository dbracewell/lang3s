"""Dependency-to-constituent parse tree conversion algorithms.

Reconstructs hierarchical Penn Treebank-style constituent trees (S, VP, NP, N_BAR,
PP, ADJP, ADVP, SBAR, PRT, XP) from dependency parses, noun chunks, and entity spans.
Supports Hobbs pronoun resolution and structural syntactic analysis.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

from lang3s.nlp.schema import AnnotationTypes, Metadata, TextAnnotation

SUBJECT_DEPS = frozenset({"nsubj", "nsubjpass", "csubj", "csubjpass", "agent"})
OBJECT_DEPS = frozenset({"dobj", "obj", "oprd"})
INDIRECT_OBJECT_DEPS = frozenset({"iobj", "dative"})
ATTRIBUTE_DEPS = frozenset({"attr", "acomp"})
PREP_OBJECT_DEPS = frozenset({"pobj"})
CLAUSE_DEPS = frozenset({"ccomp", "advcl", "relcl", "acl", "acl:relcl", "csubj", "csubjpass", "parataxis"})
PREP_DEPS = frozenset({"prep", "agent", "dative"})
NP_INTERNAL_MOD_DEPS = frozenset({"det", "amod", "compound", "nummod", "nmod", "flat", "case", "punct"})


@dataclass
class ConstituentNode:
    """A node in a sentence's constituent parse tree (S, VP, NP, N_BAR, PP, ADJP, ADVP, SBAR, PRT, XP, TOKEN)."""

    label: str
    start: int
    end: int
    sentence_index: int
    head_token: TextAnnotation | None = None
    annotation: TextAnnotation | None = None
    parent: ConstituentNode | None = field(default=None, repr=False)
    children: list[ConstituentNode] = field(default_factory=list)
    grammatical_role: str = "other"
    is_coordinated: bool = False
    is_root_s: bool = False
    has_explicit_subject: bool = False
    features: Any = None

    def add_child(self, child: ConstituentNode) -> ConstituentNode:
        """Attach a child constituent."""
        child.parent = self
        self.children.append(child)
        return child

    @property
    def text(self) -> str:
        """Return the text represented by this constituent."""
        if self.annotation is not None and self.annotation.start == self.start and self.annotation.end == self.end:
            return self.annotation.content
        if self.head_token is not None:
            doc_text = self.head_token.owner
            span_tokens = doc_text.tokens[self.start : self.end]
            if span_tokens:
                start_char = span_tokens[0].get(Metadata.START_CHAR)
                end_char = span_tokens[-1].get(Metadata.END_CHAR)
                if start_char is not None and end_char is not None:
                    return doc_text.content[start_char:end_char]
                return " ".join(t.content for t in span_tokens)
        return ""

    def iter_bfs(self) -> list[ConstituentNode]:
        """Return all nodes in this subtree in left-to-right, breadth-first order."""
        out: list[ConstituentNode] = []
        queue: deque[ConstituentNode] = deque([self])
        while queue:
            curr = queue.popleft()
            out.append(curr)
            for child in curr.children:
                queue.append(child)
        return out

    def dominates(self, other: ConstituentNode) -> bool:
        """Return True if self is an ancestor of (or identical to) other."""
        curr: ConstituentNode | None = other
        while curr is not None:
            if curr is self:
                return True
            curr = curr.parent
        return False

    def pretty_print(self, indent: int = 0) -> str:
        """Return a formatted representation of the constituent tree."""
        pad = "  " * indent
        role = f" role={self.grammatical_role}" if self.label == "NP" else ""
        coord = " coord=True" if self.is_coordinated else ""
        line = f"{pad}[{self.label} ({self.start}:{self.end}) '{self.text}'{role}{coord}]"
        if not self.children:
            return line
        child_lines = [c.pretty_print(indent + 1) for c in self.children]
        return "\n".join([line, *child_lines])


@dataclass
class _BaseNP:
    start: int
    end: int
    head_token: TextAnnotation
    annotation: TextAnnotation | None = None
    entity_annotation: TextAnnotation | None = None
    possessor_np: _BaseNP | None = None


def get_grammatical_role(dep: str) -> str:
    """Return the grammatical role associated with a constituent."""
    if dep in SUBJECT_DEPS:
        return "subject"
    if dep in OBJECT_DEPS:
        return "object"
    if dep in INDIRECT_OBJECT_DEPS:
        return "indirect_object"
    if dep in ATTRIBUTE_DEPS:
        return "attribute"
    if dep in PREP_OBJECT_DEPS:
        return "prepositional_object"
    if dep == "poss":
        return "possessor"
    if dep == "appos":
        return "appositive"
    return "other"


def _find_span_head(
    start: int,
    end: int,
    sent_tokens: list[TextAnnotation],
    sent_start: int,
) -> TextAnnotation:
    """Return the syntactic head token of the token span [start, end)."""
    span_set = set(range(start, end))
    span_toks = sent_tokens[start - sent_start : end - sent_start]
    head_tok = span_toks[-1]
    for t in span_toks:
        if t.get(Metadata.RELATION) in ("case", "punct") or t.value == "PUNCT":
            continue
        h = t.get(Metadata.HEAD)
        if h is None or h not in span_set or h == t.start:
            head_tok = t
            break
    return head_tok


def _is_valid_np_phrase_chunk(
    pc: TextAnnotation,
    sent_tokens: list[TextAnnotation],
    sent_start: int,
) -> bool:
    """Return True if an NP phrase_chunk does not span across a clause/verbal predicate."""
    span_set = set(range(pc.start, pc.end))
    span_toks = sent_tokens[pc.start - sent_start : pc.end - sent_start]
    if not span_toks:
        return False
    for t in span_toks:
        if t.value in ("VERB", "AUX"):
            dep = t.get(Metadata.RELATION, "")
            head = t.get(Metadata.HEAD)
            if dep in ("amod", "compound") and head in span_set and t.start < head:
                continue
            return False
    return True


def _split_possessor_base_np(
    start: int,
    end: int,
    head_tok: TextAnnotation,
    sent_tokens: list[TextAnnotation],
    sent_start: int,
    chunk_ann: TextAnnotation | None,
    entity_by_span: dict[tuple[int, int], TextAnnotation],
    np_chunk_by_span: dict[tuple[int, int], TextAnnotation] | None = None,
) -> _BaseNP:
    """Build a _BaseNP and recursively extract any pre-nominal possessor NP ('his', 'John's', etc.)."""
    span_tokens = sent_tokens[start - sent_start : end - sent_start]
    poss_tokens = [
        t
        for t in span_tokens
        if t.get(Metadata.RELATION) == "poss" and t.get(Metadata.HEAD) == head_tok.start and t.start < head_tok.start
    ]

    poss_base_np: _BaseNP | None = None
    if poss_tokens:
        poss_head = poss_tokens[-1]
        poss_end = poss_head.end
        poss_start = start
        if poss_head.value == "PRON":
            poss_start = poss_head.start
            poss_end = poss_head.end
        elif np_chunk_by_span:
            for (c_start, c_end), _ in np_chunk_by_span.items():
                if c_start == start and poss_head.end <= c_end <= head_tok.start:
                    # Exclude trailing possessive marker ('s) from the possessor NP span
                    while (
                        c_end > poss_head.end and sent_tokens[c_end - 1 - sent_start].get(Metadata.RELATION) == "case"
                    ):
                        c_end -= 1
                    poss_end = c_end
                    break
        poss_span = (poss_start, poss_end)
        poss_ent = entity_by_span.get(poss_span)
        poss_chunk = np_chunk_by_span.get(poss_span) if np_chunk_by_span is not None else None
        poss_ann = (
            poss_ent
            if poss_ent is not None
            else (poss_chunk if poss_chunk is not None else (poss_head if poss_start + 1 == poss_end else None))
        )
        poss_base_np = _split_possessor_base_np(
            start=poss_start,
            end=poss_end,
            head_tok=poss_head,
            sent_tokens=sent_tokens,
            sent_start=sent_start,
            chunk_ann=poss_ann,
            entity_by_span=entity_by_span,
            np_chunk_by_span=np_chunk_by_span,
        )

    ent_ann = entity_by_span.get((start, end))
    chunk_match = chunk_ann or (np_chunk_by_span.get((start, end)) if np_chunk_by_span is not None else None)
    primary_ann = ent_ann or chunk_match
    if primary_ann is None and start + 1 == end:
        primary_ann = head_tok

    return _BaseNP(
        start=start,
        end=end,
        head_token=head_tok,
        annotation=primary_ann,
        entity_annotation=ent_ann,
        possessor_np=poss_base_np,
    )


def _collect_sentence_base_nps(
    sentence: TextAnnotation,
    phrase_chunks: list[TextAnnotation] | None = None,
) -> tuple[dict[int, _BaseNP], dict[tuple[int, int], TextAnnotation]]:
    """Identify base noun phrases in a sentence, indexed by their head token index."""
    sent_tokens = sentence.tokens
    if not sent_tokens:
        return {}, {}

    sent_start = sentence.start
    sent_end = sentence.end

    if phrase_chunks is None:
        phrase_chunks = [
            pc
            for pc in sentence.annotations_of_type(AnnotationTypes.PHRASE_CHUNK)
            if sent_start <= pc.start < pc.end <= sent_end
        ]
        phrase_chunks.sort(key=lambda c: (c.start, -c.end))

    entity_by_span: dict[tuple[int, int], TextAnnotation] = {}
    for ent in sentence.entities:
        if sent_start <= ent.start < ent.end <= sent_end:
            entity_by_span[(ent.start, ent.end)] = ent

    noun_chunk_by_span: dict[tuple[int, int], TextAnnotation] = {}
    for nc in sentence.noun_chunks:
        if sent_start <= nc.start < nc.end <= sent_end:
            noun_chunk_by_span[(nc.start, nc.end)] = nc

    np_chunk_by_span: dict[tuple[int, int], TextAnnotation] = {}
    valid_np_pcs: list[TextAnnotation] = []
    for pc in phrase_chunks:
        if pc.value != "NP":
            continue
        if not _is_valid_np_phrase_chunk(pc, sent_tokens, sent_start):
            continue
        if (pc.start, pc.end) not in np_chunk_by_span:
            np_chunk_by_span[(pc.start, pc.end)] = pc
            valid_np_pcs.append(pc)

    # Merge consecutive possessive-linked NP phrase chunks (e.g. [NP 'President Donald Trump'] + [NP '’s elevation'])
    merged_np_spans: list[tuple[int, int, TextAnnotation | None]] = []
    for pc in valid_np_pcs:
        if merged_np_spans:
            prev_s, prev_e, _ = merged_np_spans[-1]
            is_adjacent = prev_e == pc.start or (
                prev_e + 1 == pc.start and sent_tokens[prev_e - sent_start].get(Metadata.RELATION) == "case"
            )
            if is_adjacent:
                first_new_tok = sent_tokens[pc.start - sent_start]
                starts_with_case = first_new_tok.get(Metadata.RELATION) == "case" or (
                    prev_e + 1 == pc.start and sent_tokens[prev_e - sent_start].get(Metadata.RELATION) == "case"
                )
                has_poss_link = any(
                    t.get(Metadata.RELATION) == "poss" and pc.start <= (t.get(Metadata.HEAD) or -1) < pc.end
                    for t in sent_tokens[prev_s - sent_start : prev_e - sent_start]
                )
                if starts_with_case or has_poss_link:
                    merged_ann = noun_chunk_by_span.get((prev_s, pc.end))
                    merged_np_spans[-1] = (prev_s, pc.end, merged_ann)
                    continue
        merged_np_spans.append((pc.start, pc.end, pc))

    raw_spans: list[tuple[int, int, TextAnnotation | None]] = []
    covered_tokens: set[int] = set()

    for s, e, ann in merged_np_spans:
        if any(t_idx in covered_tokens for t_idx in range(s, e)):
            continue
        chunk_head = _find_span_head(s, e, sent_tokens, sent_start)
        span_toks = sent_tokens[s - sent_start : e - sent_start]
        has_top_level_coord = any(
            t.start > chunk_head.start
            and t.get(Metadata.RELATION) == "conj"
            and t.get(Metadata.HEAD) == chunk_head.start
            and t.value in ("NOUN", "PROPN", "PRON", "NUM")
            for t in span_toks
        )
        if has_top_level_coord:
            # Split flat coordinated NP phrase chunk (e.g. 'John and Mary') into individual conjunct spans
            sub_start: int | None = None
            for t in span_toks:
                is_sep = t.get(Metadata.RELATION) in ("cc", "punct") or t.value in ("CCONJ", "PUNCT")
                if is_sep:
                    if sub_start is not None and sub_start < t.start:
                        sub_ann = (
                            entity_by_span.get((sub_start, t.start))
                            or np_chunk_by_span.get((sub_start, t.start))
                            or noun_chunk_by_span.get((sub_start, t.start))
                        )
                        raw_spans.append((sub_start, t.start, sub_ann))
                        sub_start = None
                else:
                    if sub_start is None:
                        sub_start = t.start
            if sub_start is not None and sub_start < e:
                sub_ann = (
                    entity_by_span.get((sub_start, e))
                    or np_chunk_by_span.get((sub_start, e))
                    or noun_chunk_by_span.get((sub_start, e))
                )
                raw_spans.append((sub_start, e, sub_ann))
            covered_tokens.update(range(s, e))
        else:
            raw_spans.append((s, e, ann))
            covered_tokens.update(range(s, e))

    for chunk in sorted(sentence.noun_chunks, key=lambda c: (c.start, -c.end)):
        if chunk.start < sent_start or chunk.end > sent_end:
            continue
        if any(t_idx in covered_tokens for t_idx in range(chunk.start, chunk.end)):
            continue
        raw_spans.append((chunk.start, chunk.end, chunk))
        covered_tokens.update(range(chunk.start, chunk.end))

    for ent in sorted(sentence.entities, key=lambda e: (e.start, -e.end)):
        if ent.start < sent_start or ent.end > sent_end:
            continue
        if any(t_idx in covered_tokens for t_idx in range(ent.start, ent.end)):
            continue
        raw_spans.append((ent.start, ent.end, ent))
        covered_tokens.update(range(ent.start, ent.end))

    # Also catch any standalone pronouns, nouns, proper nouns, or nominal arguments not in chunks
    for tok in sent_tokens:
        if tok.start in covered_tokens:
            continue
        dep = tok.get(Metadata.RELATION, "")
        tag = tok.get(Metadata.TAG, "")
        is_pron = tok.value == "PRON" or tag in ("PRP", "PRP$", "WP", "WP$")
        is_nominal_head = tok.value in ("NOUN", "PROPN") and dep not in ("compound", "flat", "amod")
        has_relcl = any(
            c.get(Metadata.HEAD) == tok.start and c.get(Metadata.RELATION) in ("relcl", "acl", "acl:relcl")
            for c in sent_tokens
        )
        is_num_np = tok.value == "NUM" and (dep in ("pobj", "nsubj", "dobj", "obj", "attr") or has_relcl)

        if is_pron:
            raw_spans.append((tok.start, tok.end, tok))
            covered_tokens.add(tok.start)
        elif is_nominal_head or is_num_np:
            left_idx = tok.start
            while left_idx > sent_start:
                prev_tok = sent_tokens[left_idx - 1 - sent_start]
                if prev_tok.start in covered_tokens:
                    break
                prev_head = prev_tok.get(Metadata.HEAD)
                prev_dep = prev_tok.get(Metadata.RELATION, "")
                if prev_head == tok.start and prev_dep in (
                    "det",
                    "amod",
                    "compound",
                    "nummod",
                    "poss",
                ):
                    left_idx = prev_tok.start
                elif prev_dep == "case" and prev_tok.content in ("'s", "’s", "'"):
                    left_idx = prev_tok.start
                elif (
                    prev_head is not None
                    and left_idx <= prev_head <= tok.start
                    and prev_dep in ("det", "amod", "compound")
                ):
                    left_idx = prev_tok.start
                else:
                    break
            raw_spans.append((left_idx, tok.end, None))
            covered_tokens.update(range(left_idx, tok.end))

    base_np_by_head: dict[int, _BaseNP] = {}
    for start, end, ann in raw_spans:
        span_toks = sent_tokens[start - sent_start : end - sent_start]
        if not span_toks:
            continue
        head_tok = _find_span_head(start, end, sent_tokens, sent_start)

        base_np = _split_possessor_base_np(
            start=start,
            end=end,
            head_tok=head_tok,
            sent_tokens=sent_tokens,
            sent_start=sent_start,
            chunk_ann=ann,
            entity_by_span=entity_by_span,
            np_chunk_by_span=np_chunk_by_span,
        )
        base_np_by_head[head_tok.start] = base_np

    return base_np_by_head, np_chunk_by_span


def build_constituent_tree(sentence: TextAnnotation) -> ConstituentNode | None:
    """
    Construct a constituent parse tree (S, VP, NP, N_BAR, PP, ADJP, ADVP, SBAR, PRT, XP)
    for a sentence from its SpaCy dependency annotations, phrase_chunks, noun_chunks, and entities.
    """
    sent_tokens = sentence.tokens
    if not sent_tokens:
        return None

    sent_start = sentence.start
    sent_end = sentence.end
    sent_idx = sentence.sentence_index

    phrase_chunks = [
        pc
        for pc in sentence.annotations_of_type(AnnotationTypes.PHRASE_CHUNK)
        if sent_start <= pc.start < pc.end <= sent_end
    ]
    phrase_chunks.sort(key=lambda c: (c.start, -c.end))

    entity_by_span: dict[tuple[int, int], TextAnnotation] = {}
    for ent in sentence.entities:
        if sent_start <= ent.start < ent.end <= sent_end:
            entity_by_span[(ent.start, ent.end)] = ent

    base_np_by_head, np_chunk_by_span = _collect_sentence_base_nps(sentence, phrase_chunks=phrase_chunks)
    base_np_tokens = {t_idx for bnp in base_np_by_head.values() for t_idx in range(bnp.start, bnp.end)}

    # Index VP phrase_chunks by their main verb token index, and other phrase_chunks by their head token index
    vp_chunk_by_verb: dict[int, tuple[int, int, TextAnnotation | None]] = {}
    other_chunk_by_head: dict[int, TextAnnotation] = {}

    for pc in phrase_chunks:
        if pc.value == "NP":
            continue
        if any(t_idx in base_np_tokens for t_idx in range(pc.start, pc.end)):
            continue
        span_toks = sent_tokens[pc.start - sent_start : pc.end - sent_start]
        if not span_toks:
            continue

        if pc.value == "VP":
            main_verbs = [
                t
                for t in span_toks
                if t.value in ("VERB", "AUX") and t.get(Metadata.RELATION) not in ("aux", "auxpass")
            ]
            if not main_verbs:
                main_verbs = [_find_span_head(pc.start, pc.end, sent_tokens, sent_start)]

            if len(main_verbs) == 1:
                v_tok = main_verbs[0]
                vp_chunk_by_verb.setdefault(v_tok.start, (pc.start, pc.end, pc))
            else:
                boundaries = [pc.start]
                for i in range(1, len(main_verbs)):
                    v_prev = main_verbs[i - 1]
                    v_curr = main_verbs[i]
                    attached_starts = [
                        t.start
                        for t in span_toks
                        if v_prev.end <= t.start < v_curr.start and t.get(Metadata.HEAD) == v_curr.start
                    ]
                    boundaries.append(min([v_curr.start, *attached_starts]))
                boundaries.append(pc.end)
                for i, v_tok in enumerate(main_verbs):
                    s_i, e_i = boundaries[i], boundaries[i + 1]
                    ann_i = pc if (s_i, e_i) == (pc.start, pc.end) else None
                    vp_chunk_by_verb.setdefault(v_tok.start, (s_i, e_i, ann_i))
        else:
            c_head = _find_span_head(pc.start, pc.end, sent_tokens, sent_start)
            other_chunk_by_head.setdefault(c_head.start, pc)

    # Direct dependency children within this sentence
    dep_children: dict[int, list[TextAnnotation]] = defaultdict(list)
    roots: list[TextAnnotation] = []
    for tok in sent_tokens:
        h = tok.get(Metadata.HEAD)
        if h is None or h == tok.start or not (sent_start <= h < sent_end):
            roots.append(tok)
        else:
            dep_children[h].append(tok)

    for h in dep_children:
        dep_children[h].sort(key=lambda t: t.start)

    def _is_clause_verb(tok: TextAnnotation, is_root: bool = False) -> bool:
        if is_root:
            return True
        dep = tok.get(Metadata.RELATION, "")
        if dep in CLAUSE_DEPS:
            return True
        if dep == "xcomp":
            has_subj = any(c.get(Metadata.RELATION) in SUBJECT_DEPS for c in dep_children.get(tok.start, []))
            if has_subj:
                return True
            parent_idx = tok.get(Metadata.HEAD)
            if parent_idx is not None:
                parent_children = dep_children.get(parent_idx, [])
                if any(c.get(Metadata.RELATION) in (OBJECT_DEPS | INDIRECT_OBJECT_DEPS) for c in parent_children):
                    return True
            return False
        if dep == "conj" and tok.value in ("VERB", "AUX"):
            return True
        return False

    def _build_possessor_node(poss_bnp: _BaseNP) -> ConstituentNode:
        poss_tok = poss_bnp.head_token
        if poss_bnp.possessor_np is not None:
            inner_poss = _build_possessor_node(poss_bnp.possessor_np)
            np_node = ConstituentNode(
                label="NP",
                start=poss_bnp.start,
                end=poss_bnp.end,
                sentence_index=sent_idx,
                head_token=poss_tok,
                annotation=poss_bnp.annotation,
                grammatical_role="possessor",
            )
            n_bar_start = inner_poss.end
            while (
                n_bar_start < poss_tok.start and sent_tokens[n_bar_start - sent_start].get(Metadata.RELATION) == "case"
            ):
                n_bar_start += 1
            n_bar = ConstituentNode(
                label="N_BAR",
                start=n_bar_start,
                end=poss_bnp.end,
                sentence_index=sent_idx,
                head_token=poss_tok,
            )
            np_node.add_child(inner_poss)
            n_bar.add_child(
                ConstituentNode(
                    label="N",
                    start=poss_tok.start,
                    end=poss_tok.end,
                    sentence_index=sent_idx,
                    head_token=poss_tok,
                    annotation=poss_tok,
                )
            )
            np_node.add_child(n_bar)
            return np_node

        np_node = ConstituentNode(
            label="NP",
            start=poss_bnp.start,
            end=poss_bnp.end,
            sentence_index=sent_idx,
            head_token=poss_tok,
            annotation=poss_bnp.annotation,
            grammatical_role="possessor",
        )
        np_node.add_child(
            ConstituentNode(
                label="PRON" if poss_tok.value == "PRON" else "N",
                start=poss_tok.start,
                end=poss_tok.end,
                sentence_index=sent_idx,
                head_token=poss_tok,
                annotation=poss_tok,
            )
        )
        return np_node

    visited_heads: set[int] = set()

    def _build_single_np(bnp: _BaseNP, role: str, include_conj: bool = True) -> ConstituentNode:
        head_tok = bnp.head_token
        visited_heads.add(head_tok.start)
        span_set = set(range(bnp.start, bnp.end))

        # Collect external dependency children attached to any token inside this base NP
        ext_children: list[TextAnnotation] = []
        conj_np_children: list[TextAnnotation] = []
        for t_idx in range(bnp.start, bnp.end):
            for c in dep_children.get(t_idx, []):
                if c.start in span_set:
                    continue
                if c.get(Metadata.RELATION) in ("punct", "case") or c.value == "PUNCT":
                    continue
                if c.get(Metadata.RELATION) == "cc" or c.value == "CCONJ":
                    continue
                if (
                    include_conj
                    and c.get(Metadata.RELATION) == "conj"
                    and (c.start in base_np_by_head or c.value in ("NOUN", "PROPN", "PRON"))
                ):
                    conj_np_children.append(c)
                else:
                    ext_children.append(c)

        ext_children.sort(key=lambda t: t.start)

        poss_node = _build_possessor_node(bnp.possessor_np) if bnp.possessor_np is not None else None
        mod_nodes: list[ConstituentNode] = []
        for ext_c in ext_children:
            sub = _build_node_for_token(ext_c, is_root=False)
            if sub is not None:
                mod_nodes.append(sub)

        if poss_node is not None or mod_nodes:
            np_node = ConstituentNode(
                label="NP",
                start=bnp.start,
                end=bnp.end,
                sentence_index=sent_idx,
                head_token=head_tok,
                annotation=bnp.annotation,
                grammatical_role=role,
            )
            n_bar_start = bnp.start
            if poss_node is not None:
                n_bar_start = poss_node.end
                while (
                    n_bar_start < head_tok.start
                    and sent_tokens[n_bar_start - sent_start].get(Metadata.RELATION) == "case"
                ):
                    n_bar_start += 1
            n_bar = ConstituentNode(
                label="N_BAR",
                start=n_bar_start,
                end=bnp.end,
                sentence_index=sent_idx,
                head_token=head_tok,
            )
            if poss_node is not None:
                np_node.add_child(poss_node)
            for m_node in mod_nodes:
                if m_node.label == "NP" and m_node.grammatical_role == "possessor":
                    np_node.add_child(m_node)
                elif m_node.end <= bnp.start and m_node.label != "NP":
                    n_bar.add_child(m_node)
            n_bar.add_child(
                ConstituentNode(
                    label="PRON" if head_tok.value == "PRON" else "N",
                    start=head_tok.start,
                    end=head_tok.end,
                    sentence_index=sent_idx,
                    head_token=head_tok,
                    annotation=head_tok,
                )
            )
            np_node.add_child(n_bar)
            for m_node in mod_nodes:
                if m_node.label == "NP" and m_node.grammatical_role == "possessor":
                    continue
                if m_node.end <= bnp.start and m_node.label != "NP":
                    continue
                if m_node.label == "NP" and m_node.grammatical_role == "appositive":
                    n_bar.add_child(m_node)
                else:
                    np_node.add_child(m_node)
        else:
            np_node = ConstituentNode(
                label="NP",
                start=bnp.start,
                end=bnp.end,
                sentence_index=sent_idx,
                head_token=head_tok,
                annotation=bnp.annotation,
                grammatical_role=role,
            )
            np_node.add_child(
                ConstituentNode(
                    label="PRON" if head_tok.value == "PRON" else "N",
                    start=head_tok.start,
                    end=head_tok.end,
                    sentence_index=sent_idx,
                    head_token=head_tok,
                    annotation=head_tok,
                )
            )

        if conj_np_children:
            conj_nodes = [np_node]
            for conj_tok in conj_np_children:
                if conj_tok.start in base_np_by_head:
                    conj_bnp = base_np_by_head[conj_tok.start]
                else:
                    conj_bnp = _BaseNP(
                        start=conj_tok.start,
                        end=conj_tok.end,
                        head_token=conj_tok,
                        annotation=conj_tok,
                    )
                conj_nodes.append(_build_single_np(conj_bnp, role=role, include_conj=True))

            coord_start = min(cn.start for cn in conj_nodes)
            coord_end = max(cn.end for cn in conj_nodes)
            coord_ann = entity_by_span.get((coord_start, coord_end)) or np_chunk_by_span.get((coord_start, coord_end))
            coord_np = ConstituentNode(
                label="NP",
                start=coord_start,
                end=coord_end,
                sentence_index=sent_idx,
                head_token=head_tok,
                annotation=coord_ann,
                grammatical_role=role,
                is_coordinated=True,
            )
            for cn in conj_nodes:
                coord_np.add_child(cn)
            return coord_np

        return np_node

    def _build_clause_node(pred_tok: TextAnnotation, is_root: bool = False) -> ConstituentNode:
        visited_heads.add(pred_tok.start)
        vp_start, vp_end, vp_ann = vp_chunk_by_verb.get(
            pred_tok.start,
            (pred_tok.start, pred_tok.end, None),
        )
        vp_span_set = set(range(vp_start, vp_end))

        # Mark internal modifier/auxiliary tokens inside the VP phrase chunk
        vp_internal_tokens: set[int] = set()
        for t_idx in vp_span_set:
            if t_idx == pred_tok.start or t_idx in base_np_by_head:
                continue
            t_obj = sent_tokens[t_idx - sent_start]
            if _is_clause_verb(t_obj, is_root=False):
                continue
            ext_deps = [
                c
                for c in dep_children.get(t_idx, [])
                if c.start not in vp_span_set and c.get(Metadata.RELATION) != "punct" and c.value != "PUNCT"
            ]
            if not ext_deps:
                vp_internal_tokens.add(t_idx)
                visited_heads.add(t_idx)

        children = [
            c
            for c in dep_children.get(pred_tok.start, [])
            if c.get(Metadata.RELATION) != "punct" and c.value != "PUNCT" and c.start not in vp_internal_tokens
        ]

        subj_tokens = [
            c for c in children if c.get(Metadata.RELATION) in SUBJECT_DEPS or c.get(Metadata.RELATION) == "expl"
        ]
        subj_token_starts = {c.start for c in subj_tokens}
        first_subj_start = subj_tokens[0].start if subj_tokens else vp_start

        left_of_vp_tokens: list[TextAnnotation] = []
        vp_tokens: list[TextAnnotation] = []

        for c in children:
            c_dep = c.get(Metadata.RELATION, "")
            c_chunk = other_chunk_by_head.get(c.start)
            if c_dep in ("aux", "auxpass", "neg", "cc"):
                continue
            if c_dep in ("mark", "prt") and c_chunk is None:
                continue
            if c.start in subj_token_starts:
                left_of_vp_tokens.append(c)
            elif c.start < first_subj_start and (
                c_dep in CLAUSE_DEPS
                or c_dep in PREP_DEPS
                or c.value == "ADP"
                or c_dep == "mark"
                or (c_chunk is not None and c_chunk.value in ("SBAR", "ADVP", "PP", "ADJP", "INTJ"))
            ):
                left_of_vp_tokens.append(c)
            else:
                vp_tokens.append(c)

        left_of_vp_tokens.sort(key=lambda t: t.start)
        vp_tokens.sort(key=lambda t: t.start)

        s_node = ConstituentNode(
            label="S",
            start=vp_start,
            end=vp_end,
            sentence_index=sent_idx,
            head_token=pred_tok,
            is_root_s=is_root,
            has_explicit_subject=len(subj_tokens) > 0,
        )

        if pred_tok.start in base_np_by_head:
            for lt in left_of_vp_tokens:
                sub = _build_node_for_token(lt, is_root=False)
                if sub is not None:
                    s_node.add_child(sub)
            np_root = _build_single_np(base_np_by_head[pred_tok.start], role="attribute")
            s_node.add_child(np_root)
            for vt in vp_tokens:
                if vt.start not in visited_heads:
                    sub = _build_node_for_token(vt, is_root=False)
                    if sub is not None:
                        s_node.add_child(sub)
            return s_node

        for lt in left_of_vp_tokens:
            sub = _build_node_for_token(lt, is_root=False)
            if sub is not None:
                s_node.add_child(sub)

        vp_node = ConstituentNode(
            label="VP",
            start=vp_start,
            end=vp_end,
            sentence_index=sent_idx,
            head_token=pred_tok,
            annotation=vp_ann,
        )

        pre_v_tokens = [vt for vt in vp_tokens if vt.start < pred_tok.start]
        post_v_tokens = [vt for vt in vp_tokens if vt.start >= pred_tok.start]

        for vt in pre_v_tokens:
            sub = _build_node_for_token(vt, is_root=False)
            if sub is not None:
                vp_node.add_child(sub)

        vp_node.add_child(
            ConstituentNode(
                label="V",
                start=pred_tok.start,
                end=pred_tok.end,
                sentence_index=sent_idx,
                head_token=pred_tok,
                annotation=pred_tok,
            )
        )

        for vt in post_v_tokens:
            sub = _build_node_for_token(vt, is_root=False)
            if sub is not None:
                vp_node.add_child(sub)

        s_node.add_child(vp_node)
        return s_node

    def _build_node_for_token(tok: TextAnnotation, is_root: bool = False) -> ConstituentNode | None:
        if tok.start in visited_heads:
            return None
        dep = tok.get(Metadata.RELATION, "")
        role = get_grammatical_role(dep)

        if _is_clause_verb(tok, is_root=is_root):
            return _build_clause_node(tok, is_root=is_root)

        if tok.start in base_np_by_head:
            return _build_single_np(base_np_by_head[tok.start], role=role)

        tok_chunk = other_chunk_by_head.get(tok.start)
        is_pp = (tok_chunk is not None and tok_chunk.value == "PP") or (
            tok_chunk is None and ((tok.value == "ADP" and dep not in ("prt", "mark")) or dep in PREP_DEPS)
        )

        if is_pp:
            pp_chunk = tok_chunk if (tok_chunk is not None and tok_chunk.value == "PP") else None
            pp_start = pp_chunk.start if pp_chunk is not None else tok.start
            pp_end = pp_chunk.end if pp_chunk is not None else tok.end
            pp_span_set = set(range(pp_start, pp_end))
            visited_heads.update(pp_span_set)
            pp_node = ConstituentNode(
                label="PP",
                start=pp_start,
                end=pp_end,
                sentence_index=sent_idx,
                head_token=tok,
                annotation=pp_chunk,
            )
            ext_pp_children: list[TextAnnotation] = []
            for t_idx in range(pp_start, pp_end):
                for c in dep_children.get(t_idx, []):
                    if c.start not in pp_span_set:
                        ext_pp_children.append(c)
            ext_pp_children.sort(key=lambda t: t.start)
            for c in ext_pp_children:
                sub = _build_node_for_token(c, is_root=False)
                if sub is not None:
                    pp_node.add_child(sub)
            return pp_node if (pp_node.children or pp_chunk is not None) else None

        if tok.start in vp_chunk_by_verb:
            vp_start, vp_end, vp_ann = vp_chunk_by_verb[tok.start]
            vp_span_set = set(range(vp_start, vp_end))
            visited_heads.add(tok.start)
            for t_idx in vp_span_set:
                if t_idx == tok.start or t_idx in base_np_by_head:
                    continue
                t_obj = sent_tokens[t_idx - sent_start]
                if _is_clause_verb(t_obj, is_root=False):
                    continue
                ext_deps = [
                    c
                    for c in dep_children.get(t_idx, [])
                    if c.start not in vp_span_set and c.get(Metadata.RELATION) != "punct" and c.value != "PUNCT"
                ]
                if not ext_deps:
                    visited_heads.add(t_idx)

            vp_node = ConstituentNode(
                label="VP",
                start=vp_start,
                end=vp_end,
                sentence_index=sent_idx,
                head_token=tok,
                annotation=vp_ann,
            )
            vp_node.add_child(
                ConstituentNode(
                    label="V",
                    start=tok.start,
                    end=tok.end,
                    sentence_index=sent_idx,
                    head_token=tok,
                    annotation=tok,
                )
            )
            for c in dep_children.get(tok.start, []):
                if c.start in visited_heads:
                    continue
                if c.get(Metadata.RELATION) in ("punct", "aux", "auxpass", "neg", "cc") or c.value == "PUNCT":
                    continue
                sub = _build_node_for_token(c, is_root=False)
                if sub is not None:
                    vp_node.add_child(sub)
            return vp_node

        if tok_chunk is not None:
            chunk_span_set = set(range(tok_chunk.start, tok_chunk.end))
            visited_heads.update(chunk_span_set)
            ext_chunk_children: list[TextAnnotation] = []
            for t_idx in range(tok_chunk.start, tok_chunk.end):
                for c in dep_children.get(t_idx, []):
                    if c.start not in chunk_span_set and c.get(Metadata.RELATION) != "punct" and c.value != "PUNCT":
                        ext_chunk_children.append(c)
            ext_chunk_children.sort(key=lambda t: t.start)

            chunk_node = ConstituentNode(
                label=tok_chunk.value,
                start=tok_chunk.start,
                end=tok_chunk.end,
                sentence_index=sent_idx,
                head_token=tok,
                annotation=tok_chunk,
            )
            for c in ext_chunk_children:
                sub = _build_node_for_token(c, is_root=False)
                if sub is not None:
                    chunk_node.add_child(sub)
            return chunk_node

        visited_heads.add(tok.start)
        child_nodes: list[ConstituentNode] = []
        for c in dep_children.get(tok.start, []):
            sub = _build_node_for_token(c, is_root=False)
            if sub is not None:
                child_nodes.append(sub)

        if not child_nodes:
            return None

        label = "VP" if tok.value in ("VERB", "AUX") else "XP"
        xp_node = ConstituentNode(
            label=label,
            start=tok.start,
            end=tok.end,
            sentence_index=sent_idx,
            head_token=tok,
        )
        for cn in child_nodes:
            xp_node.add_child(cn)
        return xp_node

    if not roots:
        roots = [sent_tokens[0]]

    if len(roots) == 1:
        root_tree = _build_node_for_token(roots[0], is_root=True)
        if root_tree is not None:
            root_tree.is_root_s = True
            root_tree.start = sent_start
            root_tree.end = sent_end
        return root_tree

    top_s = ConstituentNode(
        label="S",
        start=sent_start,
        end=sent_end,
        sentence_index=sent_idx,
        head_token=roots[0],
        is_root_s=True,
    )
    for r in roots:
        sub = _build_node_for_token(r, is_root=False)
        if sub is not None:
            sub.is_root_s = False
            top_s.add_child(sub)
    return top_s


__all__ = [
    "ATTRIBUTE_DEPS",
    "CLAUSE_DEPS",
    "ConstituentNode",
    "INDIRECT_OBJECT_DEPS",
    "NP_INTERNAL_MOD_DEPS",
    "OBJECT_DEPS",
    "PREP_DEPS",
    "PREP_OBJECT_DEPS",
    "SUBJECT_DEPS",
    "build_constituent_tree",
]
