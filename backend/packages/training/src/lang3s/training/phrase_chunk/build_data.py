"""Build the phrase chunker's training data: the openly licensed texts of the GUM corpus with CoNLL-2000 labels.

Run ``python -m lang3s.training phrase-chunk-build-data --gum-dir DIR --output-dir DIR``. The labels are derived from
GUM's phrase structure trees. The output directory appears only when the build is complete. It holds ``train.conll``,
``validation.conll``, ``test.conll`` and ``manifest.json``.
"""

import hashlib
import json
import re
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

import click

from lang3s.training.event.dataset import LabeledSentence, write_conll

RELEASE = "V11.1.0"
# The value of ``release_checksum`` for commit 72ce5ac14978a324c2fd18d49484e65292cbe316 of the GUM repository.
RELEASE_SHA256 = "201327fb3b94e8cc9e41f6d04bb683784c5e92767bf4accb1beb08637ce7e001"
CORPUS_URL = "https://gucorpling.org/gum/"
CITATION = (
    'Zeldes, Amir (2017) "The GUM Corpus: Creating Multilayer Resources in the Classroom". '
    "Language Resources and Evaluation 51(3), 581-612."
)

ANNOTATION_LICENSE = "CC BY 4.0"
TEXT_TYPE_LICENSES = {
    "academic": "CC BY 4.0",
    "bio": "CC BY-SA 3.0",
    "interview": "CC BY 2.5",
    "news": "CC BY 2.5",
    "voyage": "CC BY-SA 3.0",
}
# Documents whose license differs from that of their text type.
DOCUMENT_LICENSES = {"GUM_academic_lighting": "CC BY 3.0"}
# The license of this text could not be confirmed.
EXCLUDED_DOCUMENTS = frozenset({"GUM_academic_eegimaa"})

# GUM's name of each split. Its fourth split, test2, is another corpus.
SPLITS = {"train": "train", "dev": "validation", "test": "test"}
SPLITS_FILE = "splits.md"


# --- trees -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Node:
    """A phrase with ``children``, or a tagged ``word``. ``NP-SBJ`` has the tag ``NP`` and the function ``SBJ``."""

    tag: str
    function: str = ""
    children: tuple["Node", ...] = ()
    word: str = ""

    def words(self) -> Iterator["Node"]:
        if self.word:
            yield self
        for child in self.children:
            yield from child.words()


def parse_trees(text: str) -> list[Node]:
    """Read bracketed trees. White space, including line breaks, may separate any two parts."""
    trees: list[Node] = []
    # The parts of every open bracket: its tag, then its word or its children.
    open_parts: list[list[str | Node]] = []
    for token in re.findall(r"[()]|[^\s()]+", text):
        if token == "(":
            open_parts.append([])
        elif not open_parts:
            raise ValueError("text outside the brackets")
        elif token == ")":
            node = _build_node(open_parts.pop())
            if open_parts:
                open_parts[-1].append(node)
            else:
                trees.append(node)
        else:
            open_parts[-1].append(token)
    if open_parts:
        raise ValueError("a bracket is not closed")
    return trees


def _build_node(parts: list[str | Node]) -> Node:
    match parts:
        case [str(tag), str(word)]:
            return Node(tag, word=word)
        case [str(label), *children] if children:
            tag, _, function = label.partition("-")
            nodes = tuple(child for child in children if isinstance(child, Node))
            if len(nodes) == len(children):
                return Node(tag, function, nodes)
    raise ValueError("a bracket holds neither a tagged word nor a phrase")


# --- phrase labels -----------------------------------------------------------------------------------------------
#
# The rules follow CoNLL-2000: a phrase runs from its first word to its main word, and what comes after the main word
# forms phrases of its own. Every ``_label_*`` function returns one label for each word below the given nodes.

VERB_TAGS = frozenset({"VB", "VBD", "VBG", "VBN", "VBP", "VBZ", "MD", "TO"})
FORMS_OF_BE = frozenset({"be", "am", "is", "are", "was", "were", "been", "being", "'m", "'s", "'re", "’m", "’s", "’re"})
ADVERB_TAGS = frozenset({"RB", "RBR", "RBS"})
# Words that open a prepositional phrase or a clause. A participle can be one: "according to", "including".
PREPOSITION_TAGS = frozenset({"IN", "TO", "VBG", "VBN"})
DETERMINER_TAGS = frozenset({"DT", "PDT", "PRP$", "WDT", "WP$"})
BRACKET_TAGS = frozenset({"-LRB-", "-RRB-"})
# Punctuation inside a phrase belongs to it, but a phrase neither starts nor ends with it.
PUNCTUATION_TAGS = frozenset({",", ".", ":", "``", "''", "HYPH", "SYM"}) | BRACKET_TAGS
# Dashes, colons, semicolons and brackets always separate phrases.
SEPARATOR_TAGS = frozenset({":"}) | BRACKET_TAGS

# The phrase of a word that no phrase rule covers. Other words, such as conjunctions and punctuation, are ``O``.
WORD_PHRASES = (
    dict.fromkeys(["NN", "NNS", "NNP", "NNPS", "PRP", "EX", "CD", "FW", "$", "WP", "POS"], "NP")
    | dict.fromkeys(DETERMINER_TAGS, "NP")
    | dict.fromkeys(["JJ", "JJR", "JJS"], "ADJP")
    | dict.fromkeys(ADVERB_TAGS | {"WRB"}, "ADVP")
    | dict.fromkeys(VERB_TAGS, "VP")
    | {"IN": "PP", "RP": "PRT", "UH": "INTJ", "LS": "LST"}
)


def chunk_labels(tree: str) -> list[str]:
    """Return the CoNLL-2000 phrase label of every word of one bracketed tree."""
    return [label for node in parse_trees(tree) for label in label_tree(node)]


def label_tree(tree: Node) -> list[str]:
    return _join_hyphenated(list(tree.words()), _label_nodes([tree]))


def _join_hyphenated(words: Sequence[Node], labels: Sequence[str]) -> list[str]:
    """Keep "recitation - based" in one phrase, that of its last part. CoNLL-2000 has it as a single word."""
    joined = list(labels)
    # From right to left, so that every part of "well - to - do" gets the phrase of the last one.
    for index in range(len(words) - 2, 0, -1):
        phrase = joined[index + 1][2:]
        if words[index].tag != "HYPH" or joined[index] != "O" or joined[index - 1] == "O" or not phrase:
            continue
        if joined[index - 1][2:] != phrase:
            joined[index - 1] = f"B-{phrase}"
        joined[index] = joined[index + 1] = f"I-{phrase}"
    return joined


def _label_nodes(nodes: Iterable[Node]) -> list[str]:
    """Label neighbors that form no phrase together. Neighboring words of the same kind still share a phrase."""
    labels: list[str] = []
    for phrase, group in groupby(nodes, key=lambda node: _word_phrase(node) if node.word else node):
        if isinstance(phrase, Node):
            for node in group:
                labels += PHRASE_RULES.get(node.tag, _label_clause)(node)
        else:
            labels += _chunk(phrase, group)
    return labels


def _word_phrase(word: Node) -> str:
    return "O" if _is_negation(word) else WORD_PHRASES.get(word.tag, "O")


def _chunk(phrase: str, nodes: Iterable[Node]) -> list[str]:
    """Label all words of ``nodes`` as one phrase, apart from punctuation at its edges and around separators."""
    labels: list[str] = []
    words = [word for node in nodes for word in node.words()]
    for is_separator, group in groupby(words, key=lambda word: word.tag in SEPARATOR_TAGS):
        part = list(group)
        inside = [index for index, word in enumerate(part) if not _is_edge(word, phrase)]
        if phrase == "O" or is_separator or not inside:
            labels += ["O"] * len(part)
            continue
        first, last = inside[0], inside[-1]
        labels += ["O"] * first + [f"B-{phrase}"] + [f"I-{phrase}"] * (last - first) + ["O"] * (len(part) - last - 1)
    # A possessive ending starts a new noun phrase.
    return [
        "B-NP" if word.tag == "POS" and label == "I-NP" else label for word, label in zip(words, labels, strict=True)
    ]


def _is_edge(word: Node, phrase: str) -> bool:
    return word.tag in PUNCTUATION_TAGS or (word.tag == "CC" and phrase == "NP")


def _is_negation(node: Node) -> bool:
    return node.tag == "RB" and node.word.lower() in ("not", "n't", "n’t")


def _is_plain_adverb(node: Node) -> bool:
    return node.tag in ADVERB_TAGS and not _is_negation(node)


def _is_adverb(node: Node) -> bool:
    if node.tag == "ADVP":
        return all(word.tag in ADVERB_TAGS | {"CC"} for word in node.words())
    return node.tag in ADVERB_TAGS


def _may_separate_verbs(node: Node) -> bool:
    return _is_adverb(node) or node.tag in ("``", "''")


def _is_flat(node: Node) -> bool:
    """Whether a noun phrase takes in this modifier as a whole, because it holds no phrase of its own."""
    if node.word:
        # The number of a list item is a phrase of its own.
        return node.tag != "LS"
    return node.tag in ("ADJP", "ADVP", "QP", "NX", "NAC", "UCP", "VP", "WHADJP", "WHADVP") and all(
        _is_flat(child) for child in node.children
    )


def _label_clause(node: Node) -> list[str]:
    return _label_nodes(node.children)


def _label_noun_phrase(node: Node) -> list[str]:
    """Noun phrases do not nest: "[the end] of [the program]". One runs from its first modifier to its noun."""
    children = _split_possessor(_inline_noun_groups(node))
    labels: list[str] = []
    for flat, group in groupby(children, key=_is_flat):
        run = list(group)
        if not flat:
            labels += _label_nodes(run)
            continue
        end = _noun_end(run, alone=len(run) == len(children))
        labels += _chunk("NP", run[:end]) + _label_nodes(run[end:])
    return labels


def _inline_noun_groups(node: Node) -> list[Node]:
    """Replace the NX groups that hold phrases by their parts: "the [officials] of X and [members] of Y"."""
    children: list[Node] = []
    for child in node.children:
        children += _inline_noun_groups(child) if child.tag == "NX" and not _is_flat(child) else [child]
    return children


def _split_possessor(children: list[Node]) -> list[Node]:
    """Move a possessive ending out of the possessor, so that it starts the noun phrase it belongs to."""
    split: list[Node] = []
    for child in children:
        if child.tag == "NP" and len(child.children) > 1 and child.children[-1].tag == "POS":
            split += [Node("NP", child.function, child.children[:-1]), child.children[-1]]
        else:
            split.append(child)
    return split


def _noun_end(run: list[Node], *, alone: bool) -> int:
    """Return where the noun phrase in a run of words and flat modifiers ends; 0 if there is none."""
    nouns = [
        index
        for index, node in enumerate(run)
        if node.tag not in DETERMINER_TAGS | ADVERB_TAGS | PUNCTUATION_TAGS | {"CC", "ADJP", "ADVP", "VP"}
    ]
    if nouns:
        return nouns[-1] + 1
    # No noun: "the very rich", "this", or a whole noun phrase such as "many more".
    return len(run) if alone or any(node.tag in DETERMINER_TAGS for node in run) else 0


def _label_verb_phrase(node: Node) -> list[str]:
    """A verb phrase runs from the first auxiliary to the main verb, with the adverbs between them.

    Verbs joined directly are one phrase: "rose and fell". An adverb before the first verb is a phrase of its own.
    """
    parts = _inline_verbs(node)
    verbs = [index for index in range(len(parts)) if _is_verb(parts, index)]
    if not verbs:
        return _label_nodes(parts)
    start = verbs[0]
    end = start + 1
    for index in range(end, len(parts)):
        if index in verbs:
            end = index + 1
        elif not (_may_separate_verbs(parts[index]) or parts[index].tag in ("CC", ",", "HYPH")):
            break
    return _label_nodes(parts[:start]) + _chunk("VP", parts[start:end]) + _label_nodes(parts[end:])


def _is_verb(parts: Sequence[Node], index: int) -> bool:
    """Whether a part of a verb phrase is a verb, or the other half of a hyphenated one: "stage - managed"."""
    if parts[index].tag in VERB_TAGS:
        return True
    is_half = bool(parts[index].word) or parts[index].tag == "PRT"
    others = [other for other in (index - 2, index + 2) if 0 <= other < len(parts)]
    return is_half and any(
        parts[(index + other) // 2].tag == "HYPH" and parts[other].tag in VERB_TAGS for other in others
    )


def _inline_verbs(node: Node) -> list[Node]:
    """Replace the verb phrase that continues this one by its parts: "will (be (displayed))"."""
    parts: list[Node] = []
    continues = True
    for child in node.children:
        next_verbs = _continuing_verb_phrase(child, parts) if continues else None
        if next_verbs:
            parts += _inline_verbs(next_verbs)
            continues = False
        else:
            parts.append(child)
            continues = continues and (child.tag in VERB_TAGS or _may_separate_verbs(child))
    return parts


def _continuing_verb_phrase(node: Node, before: Sequence[Node]) -> Node | None:
    """Return the verb phrase that shares a phrase with the verb before it, as in "is expected to take".

    A clause of purpose ("used [to stop] it"), after "be" ("the goal is [to win]") or with its own subject starts a new
    phrase. So does a negated infinitive ("decided not [to go]").
    """
    if node.tag == "VP":
        return node
    is_verb_only = node.tag == "S" and len(node.children) == 1 and node.children[0].tag == "VP"
    if not is_verb_only or node.function not in ("", "NOM"):
        return None
    first_word = next(node.words())
    is_predicate = first_word.tag in ("TO", "VBG") and any(part.word.lower() in FORMS_OF_BE for part in before)
    return None if is_predicate or _is_negation(first_word) else node.children[0]


def _label_question(node: Node) -> list[str]:
    """The auxiliary before the subject is outside: "did [I] [buy] [it]". Without a subject it is a verb phrase."""
    subject = next((index for index, child in enumerate(node.children) if child.tag == "NP"), None)
    if subject is None:
        return _label_verb_phrase(node)
    labels: list[str] = []
    for child in node.children[:subject]:
        labels += ["O"] if child.tag in VERB_TAGS else _label_nodes([child])
    return labels + _label_nodes(node.children[subject:])


def _label_opening(phrase: str) -> Callable[[Node], list[str]]:
    """PP and SBAR cover only the opening words, with a word that belongs to them: "because of", "even if", "such as".

    An adverb phrase before them stays separate: "[mostly] [to] [Isfahan]".
    """

    def label(node: Node) -> list[str]:
        children = node.children
        openers = [index for index, child in enumerate(children) if child.tag in PREPOSITION_TAGS]
        # GUM tags some prepositions as adverbs: "[out] [of] [context]", "[as] [such]".
        openers = openers or [index for index, child in enumerate(children) if _is_plain_adverb(child)]
        if not openers:
            return _label_nodes(children)
        start = openers[0]
        end = start + 1
        while start > 0 and (_is_plain_adverb(children[start - 1]) or children[start - 1].tag in ("JJ", "CC")):
            start -= 1
        for index in range(end, len(children)):
            if index in openers:
                end = index + 1
            elif children[index].tag != "CC":
                break
        labels = _label_nodes(children[:start]) + _chunk(phrase, children[start:end])
        if phrase == "SBAR" and children[end:] and children[end].tag == "NN":
            # The noun of "in order to" is outside.
            labels.append("O")
            end += 1
        return labels + _label_nodes(children[end:])

    return label


def _label_modifier(phrase: str) -> Callable[[Node], list[str]]:
    """ADJP and ADVP end with their main word. A measure before it is a noun phrase: "[two years] [ago]"."""

    def label(node: Node) -> list[str]:
        children = node.children
        is_list = any(child.tag in ("CC", ",") for child in children) and not all(child.word for child in children)
        if is_list:
            return _label_nodes(children)
        start = 1 if children[0].tag == "NP" else 0
        end = start
        while end < len(children) and _is_flat(children[end]):
            end += 1
        return _label_nodes(children[:start]) + _chunk(phrase, children[start:end]) + _label_nodes(children[end:])

    return label


def _label_whole(phrase: str) -> Callable[[Node], list[str]]:
    """Particles, interjections, conjunctions such as "as well as" and list numbers are one phrase each."""

    def label(node: Node) -> list[str]:
        is_flat = all(child.word or _is_flat(child) for child in node.children)
        return _chunk(phrase, node.children) if is_flat else _label_nodes(node.children)

    return label


PHRASE_RULES: dict[str, Callable[[Node], list[str]]] = {
    **dict.fromkeys(["NP", "WHNP", "NX", "NAC", "QP"], _label_noun_phrase),
    "VP": _label_verb_phrase,
    **dict.fromkeys(["SQ", "SINV"], _label_question),
    **dict.fromkeys(["PP", "WHPP"], _label_opening("PP")),
    "SBAR": _label_opening("SBAR"),
    **dict.fromkeys(["ADJP", "WHADJP"], _label_modifier("ADJP")),
    **dict.fromkeys(["ADVP", "WHADVP"], _label_modifier("ADVP")),
    **{phrase: _label_whole(phrase) for phrase in ("PRT", "INTJ", "CONJP", "LST")},
}


# --- GUM ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Document:
    name: str
    split: str
    text_type: str
    source: str
    sentences: list[LabeledSentence]

    @property
    def license(self) -> str:
        return DOCUMENT_LICENSES.get(self.name, TEXT_TYPE_LICENSES[self.text_type])


def _read_file(gum_dir: Path, name: str) -> bytes:
    try:
        return (gum_dir / name).read_bytes()
    except FileNotFoundError as error:
        raise click.ClickException(f"The GUM directory {gum_dir} has no file {name}") from error


def _read_text(gum_dir: Path, name: str) -> str:
    try:
        return _read_file(gum_dir, name).decode("utf-8")
    except UnicodeDecodeError as error:
        raise click.ClickException(f"The file {name} in {gum_dir} is not valid UTF-8") from error


def select_documents(gum_dir: Path) -> list[tuple[str, str]]:
    """Return the split and the name of every openly licensed document, in the order of GUM's list of splits."""
    selected: list[tuple[str, str]] = []
    split = None
    for line in _read_text(gum_dir, SPLITS_FILE).splitlines():
        if line.startswith("## "):
            split = SPLITS.get(line.removeprefix("## ").strip())
        elif split and (entry := re.fullmatch(r"\s*\* (GUM_([a-z]+)_\w+)\s*", line)):
            name, text_type = entry.groups()
            if text_type in TEXT_TYPE_LICENSES and name not in EXCLUDED_DOCUMENTS:
                selected.append((split, name))
    return selected


def _tree_file(name: str) -> str:
    return f"const/{name}.ptb"


def _word_file(name: str) -> str:
    return f"dep/{name}.conllu"


def release_checksum(gum_dir: Path) -> str:
    """Return the checksum of the files that the data is built from, wherever the directory is."""
    names = [SPLITS_FILE]
    for _, name in select_documents(gum_dir):
        names += [_tree_file(name), _word_file(name)]
    checksum = hashlib.sha256()
    for name in names:
        checksum.update(f"{name} {hashlib.sha256(_read_file(gum_dir, name)).hexdigest()}\n".encode())
    return checksum.hexdigest()


def read_words(conllu: str) -> list[list[str]]:
    """Return the words of every sentence, without the rows for contractions (1-2) and omitted words (3.1)."""
    sentences = [re.findall(r"^\d+\t([^\t]+)", block, re.MULTILINE) for block in re.split(r"\n\s*\n", conllu)]
    return [words for words in sentences if words]


def read_document(gum_dir: Path, split: str, name: str) -> Document:
    trees = parse_trees(_read_text(gum_dir, _tree_file(name)))
    conllu = _read_text(gum_dir, _word_file(name))
    sentences = read_words(conllu)
    tree_words = [[word.word.replace("-LRB-", "(").replace("-RRB-", ")") for word in tree.words()] for tree in trees]
    if tree_words != sentences:
        raise ValueError("the trees and the word list differ")
    source = re.search(r"^# meta::sourceURL = (\S+)", conllu, re.MULTILINE)
    if not source:
        raise ValueError("the source address is missing")
    labels = [label_tree(tree) for tree in trees]
    return Document(name, split, name.split("_")[1], source[1], list(zip(sentences, labels, strict=True)))


def read_release(gum_dir: Path) -> list[Document]:
    """Read the openly licensed documents after checking that the directory holds the supported release."""
    if release_checksum(gum_dir) != RELEASE_SHA256:
        raise click.ClickException(f"The files in {gum_dir} are not those of GUM {RELEASE}")
    documents: list[Document] = []
    for split, name in select_documents(gum_dir):
        try:
            documents.append(read_document(gum_dir, split, name))
        except ValueError as error:
            raise click.ClickException(f"Could not read {name}: {error}") from error
    return documents


def check_labels(documents: Sequence[Document]) -> None:
    """Stop if validation or test has a label that training lacks, because the trainer refuses such data."""
    labels: dict[str, set[str]] = {split: set() for split in SPLITS.values()}
    for document in documents:
        for _, sentence_labels in document.sentences:
            labels[document.split].update(sentence_labels)
    missing = set().union(*labels.values()) - labels["train"]
    if missing:
        raise click.ClickException(f"The training split lacks labels of the other splits: {', '.join(sorted(missing))}")


# --- command -----------------------------------------------------------------------------------------------------


def build_manifest(documents: Sequence[Document]) -> dict[str, object]:
    return {
        "corpus": "GUM",
        "corpus_url": CORPUS_URL,
        "release": RELEASE,
        "annotation_license": ANNOTATION_LICENSE,
        "citation": CITATION,
        "changes": "Phrase labels in the style of CoNLL-2000 were derived from the phrase structure trees.",
        "documents": [
            {
                "name": document.name,
                "split": document.split,
                "source": document.source,
                "license": document.license,
                "sentences": len(document.sentences),
            }
            for document in documents
        ],
    }


def write_data(documents: Sequence[Document], output_dir: Path) -> None:
    """Write the data to ``output_dir``, which appears only when all files are complete."""
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    # The finished directory is moved out of the temporary one, which is removed however the build ends.
    with tempfile.TemporaryDirectory(dir=output_dir.parent, prefix=f".{output_dir.name}.") as temporary:
        directory = Path(temporary) / "data"
        directory.mkdir()
        for split in SPLITS.values():
            in_split = [document for document in documents if document.split == split]
            sentences = [sentence for document in in_split for sentence in document.sentences]
            write_conll(sentences, directory / f"{split}.conll")
        manifest = json.dumps(build_manifest(documents), indent=2, ensure_ascii=False)
        (directory / "manifest.json").write_text(manifest + "\n", encoding="utf-8")
        directory.rename(output_dir)


def print_counts(documents: Sequence[Document]) -> None:
    sentences: Counter[tuple[str, str]] = Counter()
    phrases: Counter[str] = Counter()
    for document in documents:
        sentences[document.split, document.text_type] += len(document.sentences)
        for _, labels in document.sentences:
            phrases.update(label.removeprefix("B-") for label in labels if label.startswith("B-"))
    click.echo("Sentences:")
    for split in SPLITS.values():
        for text_type in TEXT_TYPE_LICENSES:
            click.echo(f"{split} {text_type} {sentences[split, text_type]}")
    click.echo("Phrases:")
    for phrase, count in phrases.most_common():
        click.echo(f"{phrase} {count}")


@click.command()
@click.option(
    "--gum-dir",
    type=click.Path(path_type=Path),
    required=True,
    help=f"Directory of the GUM corpus, release {RELEASE}.",
)
@click.option(
    "--output-dir",
    type=click.Path(path_type=Path),
    required=True,
    help="Directory to create for the training data.",
)
def phrase_chunk_build_data_cli(gum_dir: Path, output_dir: Path) -> None:
    """Build the phrase chunker's training data from the openly licensed texts of GUM."""
    if output_dir.exists():
        raise click.ClickException(f"Output directory already exists: {output_dir}")
    try:
        documents = read_release(gum_dir)
        check_labels(documents)
        write_data(documents, output_dir)
    except OSError as error:
        raise click.ClickException(f"Could not build the data: {error}") from error
    print_counts(documents)
    click.echo(f"Wrote {sum(len(document.sentences) for document in documents)} sentences to {output_dir}")
