"""Core text representation models, span annotations, documents, and event structures.

Provides the primary data structures used throughout the Lang3s NLP stack:
- `Document`: High-level container encapsulating text, document ID, title, metadata,
  and hierarchical weak references.
- `TextObject`: Abstract base class implementing span mathematics, token offsets,
  linguistic querying (lemmas, stopwords, entities, chunks), and event frame resolution.
- `Text`: Root text body storing character strings, dense embeddings, and indexed annotations.
- `TextAnnotation`: Typed token-indexed span (tokens, sentences, named entities, noun chunks)
  providing dependency relations, coreference resolution, and syntactic tree navigation.
- `Event`: Structured event frame binding a predicate trigger to semantic roles (agent, patient, time, location).
"""

from __future__ import annotations

import abc
import bisect
import itertools
import weakref
from collections import defaultdict
from collections.abc import Iterable
from typing import Any, Literal, Optional, Self

import numpy as np
import shortuuid
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from lang3s.core import config
from lang3s.core.extra.collections import binary_search
from lang3s.nlp.language import get_language

from ._source import source_component
from .annotation_types import AnnotationTypes
from .metadata import Metadata
from .validator import NumpyArray


def _token_offset_match(target: int, low: int, high: int) -> int:
    """Binary search comparator matching a character offset against a token span `[low, high)`.

    Args:
        target: Target character offset.
        low: Token start character offset (inclusive).
        high: Token end character offset (exclusive).

    Returns:
        0 if `target` is within `[low, high)`, -1 if `target < low`, 1 if `target >= high`.
    """
    if low <= target < high:
        return 0
    return -1 if target < low else 1


def start_end_key(a: TextObject) -> tuple[int, int]:
    """Sorting key extracting the `(start, end)` token offsets of a text object.

    Args:
        a: A TextObject or TextAnnotation instance.

    Returns:
        Tuple of `(start, end)` token indices.
    """
    return a.start, a.end


class Document(BaseModel):
    """Primary document entity containing parsed text, annotations, and metadata.

    Attributes:
        text: Root `Text` instance containing the document content and annotations.
        title: Document title or headline string.
        id: Unique identifier for the document.
        metadata_json: Arbitrary dictionary storing document-level metadata (e.g. language, URL, author).
    """

    model_config = ConfigDict(from_attributes=True)
    text: Text
    title: str
    id: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)

    def __contains__(self, item: str) -> bool:
        """Check whether a key exists in document metadata."""
        return item in self.metadata_json

    def __setitem__(self, key: str, value: Any) -> None:
        """Set a metadata value."""
        self.metadata_json[key] = value

    def __delitem__(self, key: str) -> None:
        """Remove a metadata key if present."""
        if key in self.metadata_json:
            del self.metadata_json[key]

    def __getitem__(self, key: str) -> Any:
        """Retrieve a metadata value, returning None if missing."""
        return self.metadata_json.get(key, None)

    def __str__(self) -> str:
        return f"Document(id={self.id}, title={self.title})"

    def __repr__(self) -> str:
        return f"Document(id={self.id}, title={self.title})"

    def get(self, key: str, default: Any = None) -> Any:
        """Return metadata for a key, or the supplied default if not present.

        Args:
            key: Metadata attribute name.
            default: Fallback value if `key` does not exist.

        Returns:
            The metadata value or `default`.
        """
        return self.metadata_json.get(key, default)

    @model_validator(mode="after")
    def wire_up_children(self) -> Document:
        """Attach weak references from child text and annotations back to this Document.

        Prevents circular reference memory leaks while ensuring annotations can access
        document-level language settings and metadata.

        Returns:
            The wired-up Document instance.
        """
        self._link_children()
        return self

    def _link_children(self) -> None:
        """Point the text's and every annotation's ``document_ref`` at this Document."""
        self.text.document_ref = weakref.ref(self)
        for annotation in self.text.annotations:
            annotation.document_ref = weakref.ref(self)

    def __setstate__(self, state: dict[str, Any]) -> None:
        """Restore unpickled state and rewire document references."""
        super().__setstate__(state)
        self.wire_up_children()  # type:ignore

    def __deepcopy__(self, memo: dict[int, Any] | None = None) -> Self:
        """Deep-copy the document and point the copy's text and annotations back at the copy.

        ``copy.deepcopy`` keeps ``weakref.ref`` objects as they are, so the copied children would otherwise still
        reference this document. ``model_copy(deep=True)`` goes through this method too.
        """
        clone = super().__deepcopy__(memo)
        clone._link_children()
        return clone

    @property
    def language(self) -> str:
        """Return the document ISO language code (e.g. 'en', 'es'), defaulting to 'en'."""
        return self.metadata_json.get("language", "en")

    @staticmethod
    def create_text_document(
        *,
        document_id: str,
        document_title: str,
        document_metadata: dict[str, Any] | None = None,
        text_content: str,
        text_metadata: dict[str, Any] | None = None,
    ) -> Document:
        """Construct a new Document wrapping raw text and initializing default embeddings.

        Args:
            document_id: Unique string identifier for the document.
            document_title: Human-readable title or headline.
            document_metadata: Optional document-level metadata dictionary.
            text_content: Raw character string of the document body.
            text_metadata: Optional text-level metadata dictionary.

        Returns:
            An instantiated and cross-referenced `Document` object.
        """
        text_object = Text(
            id=shortuuid.uuid(),
            start=0,
            end=0,
            document_id=document_id,
            content=text_content,
            metadata_json=text_metadata or {},
            embedding=np.zeros(config.semantic_embedding_dimension),
        )
        document = Document(
            id=document_id,
            title=document_title,
            metadata_json=document_metadata or {},
            text=text_object,
        )
        text_object.document_ref = weakref.ref(document)
        return document

    def detach(self) -> None:
        """Cleanly detach and deallocate the child text tree and metadata references."""
        if self.text is not None:
            self.text.detach()
            del self.text
        self.text = None  # type: ignore
        self.metadata_json.clear()


class TextObject(BaseModel, metaclass=abc.ABCMeta):
    """Abstract base class for text spans and document bodies with token-indexed offsets.

    Attributes:
        id: Unique identifier for this text or span object.
        start: Zero-based starting token offset (inclusive).
        end: Zero-based ending token offset (exclusive).
        content: Raw surface string spanned by this object.
        document_id: Identifier of the containing parent Document.
        metadata_json: Arbitrary dictionary storing annotations and linguistic metadata.
        document_ref: Weak reference to the parent Document.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, from_attributes=True)
    id: str = Field(default_factory=lambda: str(shortuuid.uuid()))
    start: int
    end: int
    content: str
    document_id: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)

    document_ref: Optional[weakref.ReferenceType[Document]] = Field(default=None, exclude=True)

    def __getstate__(self) -> dict[str, Any]:
        """Exclude non-picklable weakref instances during serialization."""
        state = super().__getstate__().copy()
        d_dict = state["__dict__"].copy()
        d_dict["document_ref"] = None
        state["__dict__"] = d_dict
        return state

    @property
    def owner(self) -> Text:
        """Return the root Text instance containing this text object."""
        return self.document.text

    @property
    def document(self) -> Document:
        """Return the parent Document instance associated via weak reference.

        Raises:
            AttributeError: If the weak reference is dead or unassigned.
        """
        if self.document_ref is not None:
            owner_obj = self.document_ref()
            if owner_obj is not None:
                return owner_obj
        raise AttributeError("Document reference not found.")

    def __str__(self) -> str:
        return self.content

    def __repr__(self) -> str:
        return self.content

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, TextObject):
            return NotImplemented
        return type(self) is type(other) and self.id == other.id

    def __hash__(self) -> int:
        return hash(self.id)

    def __contains__(self, item: str) -> bool:
        return item in self.metadata_json

    def __setitem__(self, key: str, value: Any) -> None:
        self.metadata_json[key] = value

    def __delitem__(self, key: str) -> None:
        if key in self.metadata_json:
            del self.metadata_json[key]

    def __getitem__(self, key: str) -> Any:
        return self.metadata_json.get(key, None)

    def get(self, key: str, default: Any = None) -> Any:
        """Return metadata for `key`, or `default` if absent."""
        return self.metadata_json.get(key, default)

    @property
    def tokens(self) -> list[TextAnnotation]:
        """Return all token annotations enclosed within this span."""
        return self.annotations_of_type(AnnotationTypes.TOKEN)

    @property
    def sentences(self) -> list[TextAnnotation]:
        """Return all sentence annotations enclosed within this span."""
        return self.annotations_of_type(AnnotationTypes.SENTENCE)

    @property
    def sentence(self) -> TextAnnotation:
        """Return the primary sentence annotation enclosing this span.

        Raises:
            RuntimeError: If no enclosing sentence annotation is found.
        """
        sentences = self.annotations_of_type(AnnotationTypes.SENTENCE)
        if len(sentences) == 0:
            raise RuntimeError("No sentences found")
        return sentences[0]

    @property
    @abc.abstractmethod
    def is_stopword(self) -> bool:
        """Return whether this text span consists entirely of stopwords."""
        raise NotImplementedError()

    @property
    @abc.abstractmethod
    def lemma(self) -> str:
        """Return the lemmatized representation of this text span."""
        raise NotImplementedError()

    @property
    def entities(self) -> list[TextAnnotation]:
        """Return all named entity annotations enclosed within this span."""
        return self.annotations_of_type(AnnotationTypes.ENTITY)

    @property
    def noun_chunks(self) -> list[TextAnnotation]:
        """Return all noun chunk annotations enclosed within this span."""
        return self.annotations_of_type(AnnotationTypes.NOUN_CHUNK)

    @abc.abstractmethod
    def annotations_of_type(self, annotation_type: str) -> list[TextAnnotation]:
        """Return all annotations of a given type overlapping or contained in this span.

        Args:
            annotation_type: String type tag (e.g., 'token', 'entity', 'noun_chunk').

        Returns:
            List of matching `TextAnnotation` instances.
        """
        raise NotImplementedError()

    def interleave(self, annotation_type: str) -> list[TextAnnotation]:
        """Merge tokens and higher-level annotations into an interleaved, non-overlapping sequence.

        Where an annotation of `annotation_type` exists, it replaces the underlying tokens
        that it spans. Unannotated tokens remain untouched in order.

        Args:
            annotation_type: Annotation type to overlay onto the token sequence.

        Returns:
            Sorted list of annotations and uncovered tokens.
        """
        anns = self.annotations_of_type(annotation_type)
        if not anns:
            return self.tokens

        toks = self.tokens
        anns = sorted(anns, key=start_end_key)
        toks = sorted(toks, key=start_end_key)

        out = []
        ti = 0
        ai = 0
        nt = len(toks)
        na = len(anns)

        while ti < nt or ai < na:
            if ai >= na:
                out.extend(toks[ti:])
                break
            if ti >= nt:
                out.extend(anns[ai:])
                break

            tok = toks[ti]
            ann = anns[ai]

            if ann.start <= tok.start:
                out.append(ann)
                ai += 1
                # Skip all tokens covered by this annotation span
                while ti < nt and toks[ti].start < ann.end:
                    ti += 1
            else:
                out.append(tok)
                ti += 1

        return out

    def overlaps(self, other: TextObject, ignore_document_id: bool = False) -> bool:
        """Determine whether this span overlaps with another span in token index space.

        Args:
            other: Another TextObject to compare against.
            ignore_document_id: If True, evaluates token span overlap even if document IDs differ.

        Returns:
            True if the spans overlap, False otherwise.
        """
        if not ignore_document_id and self.document_id != other.document_id:
            return False
        return self.start < other.end and self.end > other.start

    def to_string(
        self,
        *,
        ignore_stopwords: bool = False,
        lemmatize: bool = True,
        lowercase: bool = True,
    ) -> str:
        """Convert this span into a normalized string with configurable token transformations.

        Args:
            ignore_stopwords: If True, filters out stopword tokens.
            lemmatize: If True, uses lemmas instead of raw token strings.
            lowercase: If True, converts all output tokens to lower case.

        Returns:
            A space-delimited string of transformed tokens.
        """
        output = []
        for token in self.tokens:  # type:ignore
            token_str = token.content
            if ignore_stopwords and token.is_stopword:
                continue
            if lemmatize:
                token_str = token.lemma or token.content
            if lowercase and token_str:
                token_str = token_str.lower()
            output.append(token_str)
        return " ".join(output)

    @property
    def frames(self) -> list[Event]:
        """Extract semantic event frames associated with event annotations within this span.

        Inspects each event trigger annotation and resolves references to its agent,
        patient, and complement arguments from document annotations.

        Returns:
            List of populated `Event` frames.
        """
        if getattr(self, "is_eventive", False):
            return []

        events = []
        for trigger in self.annotations_of_type("event"):
            agent = None
            if trigger[Metadata.AGENT]:
                agent = self.owner.get_annotation(str(trigger[Metadata.AGENT]))

            patient = None
            if trigger[Metadata.PATIENT]:
                patient = self.owner.get_annotation(str(trigger[Metadata.PATIENT]))

            complement = None
            if trigger[Metadata.COMPLEMENT]:
                complement = self.owner.get_annotation(str(trigger[Metadata.COMPLEMENT]))

            if agent or patient or complement:
                events.append(
                    Event(
                        trigger=trigger,
                        type_=trigger.value,
                        agent=agent,
                        patient=patient,
                        complement=complement,
                    )
                )
        return events


class Text(TextObject):
    """Root document text body containing all annotations and fast indexed lookup structures.

    Attributes:
        embedding: Document-level semantic embedding vector.
        annotations: Flat list of all attached `TextAnnotation` spans.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, from_attributes=True)
    embedding: NumpyArray = Field(default_factory=lambda: np.zeros(config.semantic_embedding_dimension))
    annotations: list[TextAnnotation] = Field(default_factory=list)
    _tokens: list[TextAnnotation] = PrivateAttr(default_factory=list)
    _sentences: list[TextAnnotation] = PrivateAttr(default_factory=list)
    _annotation_by_id: dict[str, TextAnnotation] = PrivateAttr(default_factory=dict)
    _sorted_annotations: list[TextAnnotation] = PrivateAttr(default_factory=list)
    _sorted_starts: list[int] = PrivateAttr(default_factory=list)
    _max_span_length: int = PrivateAttr(default=0)

    def create_span(
        self,
        start: int,
        end: int,
        source: str,
        type_: str = "span",
        value: str = "",
        metadata_json: dict[str, Any] | None = None,
    ) -> TextAnnotation:
        """Create a new `TextAnnotation` span covering `tokens[start:end]` without attaching it.

        Args:
            start: Start token index (inclusive).
            end: End token index (exclusive).
            source: Producing pipeline component identifier.
            type_: Annotation type tag (defaults to "span").
            value: Categorical value or label.
            metadata_json: Optional dictionary of attributes.

        Returns:
            Unattached `TextAnnotation` instance.
        """
        span_tokens = self.tokens[start:end]
        if not span_tokens:
            raise ValueError(f"Cannot create span for empty token range [{start}, {end})")
        start_char = span_tokens[0]["start_char"]
        end_char = span_tokens[-1]["end_char"]
        content = self.content[start_char:end_char] if start_char is not None and end_char is not None else ""
        return TextAnnotation(
            id=shortuuid.uuid(),
            start=start,
            end=end,
            content=content,
            sentence_index=min((t.sentence_index for t in span_tokens)),
            type_=type_,
            value=value,
            source=source,
            metadata_json=metadata_json or {},
            embedding=np.mean([t.embedding for t in span_tokens], axis=0),
            document_ref=weakref.ref(self.document),
            document_id=self.document_id,
        )

    def create_span_from_annotations(
        self,
        annotations: Iterable[TextAnnotation],
        source: str,
        type_: str = "span",
        value: str = "",
        metadata_json: dict[str, Any] | None = None,
    ) -> TextAnnotation:
        """Create a new span covering the outer bounds of a collection of annotations.

        Args:
            annotations: Iterable of annotations whose span envelope should be covered.
            source: Producing component identifier.
            type_: Annotation type tag.
            value: Categorical value or label.
            metadata_json: Optional metadata dictionary.

        Returns:
            Unattached `TextAnnotation` covering the minimum start and maximum end.
        """
        ann_list = list(annotations)
        if not ann_list:
            raise ValueError("Cannot create span from empty annotations")
        start = min(ann_list, key=lambda x: (x.start, -x.end)).start
        end = max(ann_list, key=lambda x: x.end).end
        span_tokens = self.tokens[start:end]
        if not span_tokens:
            raise ValueError(f"Cannot create span for empty token range [{start}, {end})")
        start_char = span_tokens[0]["start_char"]
        end_char = span_tokens[-1]["end_char"]
        content = self.content[start_char:end_char] if start_char is not None and end_char is not None else ""
        return TextAnnotation(
            id=shortuuid.uuid(),
            start=start,
            end=end,
            content=content,
            sentence_index=min((t.sentence_index for t in span_tokens)),
            type_=type_,
            value=value,
            source=source,
            metadata_json=metadata_json or {},
            embedding=np.mean([t.embedding for t in span_tokens], axis=0),
            document_ref=weakref.ref(self.document),
            document_id=self.document_id,
        )

    def add_annotation(
        self,
        *,
        id: str | None = None,
        content: str,
        start: int,
        end: int,
        sentence_index: int,
        type_: str,
        value: str,
        source: str,
        embedding: np.ndarray | None = None,
        metadata_json: dict[str, Any] | None = None,
        mark_dirty: bool = False,
    ) -> TextAnnotation:
        """Create, instantiate, and attach a new annotation to this text object.

        Args:
            id: Optional explicit UUID (generated automatically if omitted).
            content: Surface text content spanned by the annotation.
            start: Start token offset (inclusive).
            end: End token offset (exclusive).
            sentence_index: Index of the enclosing sentence.
            type_: Type tag (e.g. 'token', 'sentence', 'entity').
            value: Tag value or classification label.
            source: Identifier of the producing annotator component.
            embedding: Optional dense embedding vector.
            metadata_json: Optional dictionary of attributes.
            mark_dirty: If True, invalidates cached relations on overlapping tokens.

        Returns:
            The newly created and attached `TextAnnotation`.
        """
        new_annotation = TextAnnotation(
            id=id or shortuuid.uuid(),
            start=start,
            end=end,
            content=content,
            sentence_index=sentence_index,
            type_=type_,
            value=value,
            source=source,
            metadata_json=metadata_json or {},
            embedding=embedding if embedding is not None else np.zeros(config.semantic_embedding_dimension),
            document_ref=weakref.ref(self.document),
            document_id=self.document_id,
        )
        return self.attach_annotation(new_annotation, mark_dirty)

    @property
    def tokens(self) -> list[TextAnnotation]:
        """Return all token annotations in order, caching on first access."""
        if not self._tokens:
            self._tokens = [annotation for annotation in self.annotations if annotation.type_ == AnnotationTypes.TOKEN]
        return self._tokens

    @property
    def sentences(self) -> list[TextAnnotation]:
        """Return all sentence annotations in order, caching on first access."""
        if not self._sentences:
            self._sentences = [
                annotation for annotation in self.annotations if annotation.type_ == AnnotationTypes.SENTENCE
            ]
        return self._sentences

    @property
    def sentence(self) -> TextAnnotation:
        """Return the first sentence annotation of the document."""
        if not self.sentences:
            raise RuntimeError("This text does not have any sentences.")
        return self.sentences[0]

    def ensure_sorted_index(self) -> tuple[list[TextAnnotation], list[int], int]:
        """Public wrapper for `_ensure_sorted_index`."""
        return self._ensure_sorted_index()

    def _ensure_id_index(self) -> dict[str, TextAnnotation]:
        """Ensure the O(1) annotation ID lookup dictionary is synced with `self.annotations`."""
        if len(self._annotation_by_id) != len(self.annotations):
            self._annotation_by_id = {a.id: a for a in self.annotations}
        return self._annotation_by_id

    def _ensure_sorted_index(self) -> tuple[list[TextAnnotation], list[int], int]:
        """Ensure the sorted annotation index and max span length are built once per batch of changes."""
        if not self._sorted_annotations and self.annotations:
            self._sorted_annotations = sorted(self.annotations, key=start_end_key)
            self._sorted_starts = [a.start for a in self._sorted_annotations]
            self._max_span_length = max((a.end - a.start for a in self._sorted_annotations), default=0)
        return self._sorted_annotations, self._sorted_starts, self._max_span_length

    def get_annotation(self, annotation_id: str | None) -> TextAnnotation | None:
        """Return the annotation matching `annotation_id`, or None if not found.

        Args:
            annotation_id: Unique string ID of the target annotation.

        Returns:
            The matching `TextAnnotation` or None.
        """
        if not annotation_id:
            return None
        return self._ensure_id_index().get(annotation_id)

    @property
    def is_stopword(self) -> bool:
        """Document text is never treated as a stopword."""
        return False

    @property
    def owner(self) -> Text:
        """Self-referential accessor returning this Text instance."""
        return self

    @property
    def lemma(self) -> str:
        """Space-concatenated sequence of all token lemmas in the document."""
        return " ".join(t.lemma for t in self.tokens)

    def annotations_of_type(self, annotation_type: str) -> list[TextAnnotation]:
        """Retrieve all annotations matching `annotation_type`.

        Args:
            annotation_type: String type tag (e.g. 'token', 'sentence', 'entity').

        Returns:
            List of matching `TextAnnotation` instances.
        """
        if annotation_type == AnnotationTypes.TOKEN:
            return self.tokens
        elif annotation_type == AnnotationTypes.SENTENCE:
            return self.sentences

        return [a for a in self.annotations if a.type_ == annotation_type]

    def remove_annotations(
        self,
        sources: list[str] | None = None,
        types: list[str] | None = None,
    ) -> None:
        """Remove annotations matching specified sources or types and clear dependent caches.

        Args:
            sources: Optional list of component names to purge. An annotation matches on the component of its
                source (``"ner"`` matches ``"ner@<model>"`` and a legacy ``"ner"``).
            types: Optional list of annotation type names to purge.
        """
        source_set = set(sources or [])
        types_set = set(types or [])
        remaining: list[TextAnnotation] = []
        for ann in self.annotations:
            if source_component(ann.source) in source_set or ann.type_ in types_set:
                ann.detach()
                del ann
            else:
                remaining.append(ann)
        self.annotations = remaining
        self._tokens.clear()
        self._sentences.clear()
        self._annotation_by_id = {a.id: a for a in remaining}
        self._sorted_annotations.clear()
        self._sorted_starts.clear()
        self._max_span_length = 0
        for ann in self.annotations:
            ann._annotations = defaultdict(list)  # pyright: ignore[reportPrivateUsage]
            ann._tokens = []  # pyright: ignore[reportPrivateUsage]

    def detach(self) -> None:
        """Detach and release all annotations, tokens, sentences, and embeddings."""
        for annotation in self.annotations:
            annotation.detach()
            del annotation
        self._tokens.clear()
        self._sentences.clear()
        self._annotation_by_id.clear()
        self._sorted_annotations.clear()
        self._sorted_starts.clear()
        self._max_span_length = 0
        self.annotations.clear()
        self.embedding = None  # type:ignore
        self.metadata_json.clear()

    def tag_data(self) -> tuple[list[TextAnnotation], list[list[TextAnnotation]], list[list[str]]]:
        """Extract structured sentences, token annotations, and raw token strings for taggers.

        Returns:
            Tuple of `(sentences, tokens_per_sentence, token_strings_per_sentence)`.
        """
        sentences = []
        tokens = []
        token_strs = []

        for sent in self.sentences:
            sentences.append(sent)
            tokens.append(sent.tokens)
            token_strs.append([tok.content for tok in sent.tokens])

        return sentences, tokens, token_strs

    def get_token_for_char_offset(
        self, char_offset: int, *, snap: Literal["forward", "backward"] = "forward"
    ) -> TextAnnotation:
        """Find the token spanning a specific character offset using binary search.

        Args:
            char_offset: Zero-based character offset within the document content string.
            snap: Direction to snap when `char_offset` falls on whitespace outside any token. `"forward"`
                returns the next token (or the last token when past it); use it for span start offsets.
                `"backward"` returns the token ending at or before the offset (or the first token when before
                it); use it for span end offsets so a trailing space never pulls in the next token.

        Returns:
            The `TextAnnotation` token enclosing `char_offset`, or the token chosen by `snap` if
            `char_offset` falls on whitespace.

        Raises:
            ValueError: If the document has no tokens or `char_offset` is out of bounds.
        """
        tokens = self.tokens
        if not tokens:
            raise ValueError("Cannot look up character offset on a Text object with no tokens.")
        if char_offset < 0 or char_offset >= len(self.content):
            raise ValueError(
                f"Character offset {char_offset} is out of bounds for content of length {len(self.content)}."
            )

        def match_fn(token: TextAnnotation) -> int:
            return _token_offset_match(char_offset, token["start_char"], token["end_char"])

        index = binary_search(
            tokens,
            match_fn,
        )
        if index != -1:
            return tokens[index]

        # If char_offset falls on whitespace, snap to the next (forward) or preceding (backward) token
        low = 0
        high = len(tokens) - 1
        while low <= high:
            mid = (low + high) // 2
            if tokens[mid]["end_char"] <= char_offset:
                low = mid + 1
            else:
                high = mid - 1
        if snap == "backward":
            return tokens[max(low - 1, 0)]
        if low < len(tokens):
            return tokens[low]
        return tokens[-1]

    def clear_cache(self) -> None:
        """Invalidate cached token and annotation collections on all attached annotations."""
        self._sorted_annotations.clear()
        self._sorted_starts.clear()
        self._max_span_length = 0
        for ann in self.annotations:
            ann._tokens = []  # pyright: ignore[reportPrivateUsage]
            ann._annotations = defaultdict(list)  # pyright: ignore[reportPrivateUsage]

    def attach_annotation(
        self,
        annotation: TextAnnotation,
        mark_dirty: bool = False,
    ) -> TextAnnotation:
        """Attach an existing `TextAnnotation` instance if not already present.

        Args:
            annotation: The annotation to attach.
            mark_dirty: If True, clears caches on all tokens spanned by this annotation.

        Returns:
            The attached `TextAnnotation`.
        """
        if annotation is None:
            return annotation

        id_index = self._ensure_id_index()
        if annotation.id in id_index:
            return annotation

        if annotation.type_ == AnnotationTypes.TOKEN:
            _ = self.tokens
        elif annotation.type_ == AnnotationTypes.SENTENCE:
            _ = self.sentences

        self.annotations.append(annotation)
        id_index[annotation.id] = annotation

        self._sorted_annotations.clear()
        self._sorted_starts.clear()
        self._max_span_length = 0
        if annotation.type_ == AnnotationTypes.TOKEN:
            self._tokens.append(annotation)
            self.end = len(self._tokens)
        elif annotation.type_ == AnnotationTypes.SENTENCE:
            self._sentences.append(annotation)

        if mark_dirty:
            for token in annotation.tokens:
                token.clear_cache()

        return annotation

    def find(self, text: str, start: int = 0) -> TextAnnotation | None:
        """Search document content for an exact string substring and return the matched token span.

        Args:
            text: Substring to locate.
            start: Character offset at which to start searching.

        Returns:
            A `TextAnnotation` span covering the matched tokens, or None if not found or the match covers
            only whitespace.
        """
        if not text:
            return None
        try:
            index = self.content.index(text, start)
            start_token = self.get_token_for_char_offset(index)
            end_char = index + len(text)
            end_token = self.get_token_for_char_offset(end_char - 1, snap="backward")
            # Snapping can land on an edge token that the match never touches (whitespace before the first or
            # after the last token), so require the resolved tokens to actually overlap [index, end_char).
            if (
                end_token.start < start_token.start
                or end_token["start_char"] >= end_char
                or start_token["end_char"] <= index
            ):
                return None
            return self.create_span(
                start_token.start,
                end_token.end,
                "find",
                "span",
                metadata_json={"SEARCH": text},
            )
        except ValueError:
            return None

    def get_annotation_sources(self) -> set[str]:
        """Return the set of unique annotation sources.

        These are full source strings: ``component@version`` for annotations created since story 060, and the bare
        component (for example ``"ner"``) for legacy annotations. Use ``source_component`` to get the component.
        """
        return {a.source for a in self.annotations}


class TextAnnotation(TextObject):
    """Linguistic or semantic annotation span indexed by start and end token offsets.

    Attributes:
        start: Starting token index (inclusive).
        end: Ending token index (exclusive).
        sentence_index: Zero-based sentence index containing this annotation.
        type_: Annotation category identifier (e.g. 'token', 'entity', 'noun_chunk').
        value: Label or classification value (e.g. 'PERSON', 'NP').
        source: Component or model that created this annotation.
        embedding: Dense vector representation for this span.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, from_attributes=True)
    start: int
    end: int
    sentence_index: int
    type_: str
    value: str
    source: str
    kb_id: int | None = None

    _tokens: list[TextAnnotation] = PrivateAttr(default_factory=list)
    _annotations: dict[str, list[TextAnnotation]] = PrivateAttr(default_factory=dict)

    embedding: NumpyArray = Field(default_factory=lambda: np.zeros(config.semantic_embedding_dimension))

    def __hash__(self) -> int:
        return hash(self.id)

    def __ensure_tokens(self) -> None:
        """Populate internal cached list of tokens spanned by this annotation."""
        if not self._tokens:
            self._tokens = []
            self._tokens.extend(self.owner.tokens[self.start : self.end])

    def __ensure_annotations(self) -> None:
        """Populate internal lookup map of other annotations overlapping this span."""
        if not self._annotations:
            self._annotations = defaultdict(list)
            owner = self.owner
            sorted_anns, sorted_starts, max_len = owner.ensure_sorted_index()
            # Any annotation overlapping [self.start, self.end) must have:
            # 1) annotation.start < self.end
            # 2) annotation.end > self.start => annotation.start >= self.start - max_len
            low_idx = bisect.bisect_left(sorted_starts, max(0, self.start - max_len))
            high_idx = bisect.bisect_left(sorted_starts, self.end)
            for idx in range(low_idx, high_idx):
                annotation = sorted_anns[idx]
                if annotation.end > self.start and annotation.document_id == self.document_id:
                    self._annotations[annotation.type_].append(annotation)

    @property
    def annotations(self) -> list[TextAnnotation]:
        """Return all annotations overlapping with this span."""
        self.__ensure_annotations()
        return list(itertools.chain.from_iterable((self._annotations.values())))

    @property
    def tokens(self) -> list[TextAnnotation]:
        """Return token annotations enclosed within this span."""
        if self.type_ == AnnotationTypes.TOKEN:
            return [self]
        self.__ensure_tokens()
        return self._tokens

    def annotations_of_type(self, annotation_type: str) -> list[TextAnnotation]:
        """Return annotations overlapping this span matching `annotation_type`.

        Args:
            annotation_type: Target annotation type string.

        Returns:
            List of matching `TextAnnotation` instances.
        """
        if annotation_type == AnnotationTypes.TOKEN:
            return self.tokens
        self.__ensure_annotations()
        return self._annotations.get(annotation_type, [])

    def clear_cache(self) -> None:
        """Clear cached tokens and overlapping annotation maps."""
        if self.type_ == AnnotationTypes.TOKEN:
            if self._annotations:
                prev_annotations = self._annotations
                self._annotations = defaultdict(list)
                for other in itertools.chain.from_iterable(prev_annotations.values()):
                    if other is not self:
                        other.clear_cache()
        self._tokens = []
        self._annotations = defaultdict(list)

    def text_with_coref(self) -> str:
        """Render surface text with pronouns replaced by their resolved coreference mentions."""
        if not self.tokens:
            return ""
        parts = ""
        last_start = self.tokens[0]["start_char"]
        need_whitespace = get_language(self.document.language).uses_whitespace
        for token in self.tokens:
            coref = token.coref
            if need_whitespace and token["start_char"] is not None and last_start is not None:
                parts += " " * (token["start_char"] - last_start)
                last_start = token["end_char"]
            parts += coref.content

        return parts.strip()

    @property
    def is_eventive(self) -> bool:
        """Return True if this annotation carries semantic agent or patient event roles."""
        return self.get(Metadata.AGENT) is not None or self.get(Metadata.PATIENT) is not None

    @property
    def dep(self) -> str:
        """Return the syntactic dependency relation (e.g. 'nsubj', 'dobj'), defaulting to 'ROOT'."""
        if self.type_ == AnnotationTypes.TOKEN:
            return self.get(Metadata.RELATION, "ROOT")
        if not self.tokens:
            return "ROOT"
        return self.head.get(Metadata.RELATION, "ROOT")

    @property
    def parent(self) -> Optional[TextAnnotation]:
        """Return the syntactic dependency head token of this token or span."""
        if self.type_ == AnnotationTypes.TOKEN:
            head: int | None = self.get(Metadata.HEAD, None)  # pyright: ignore[reportRedeclaration]
            if head is None or head == self.start:
                return None
            return self.owner.tokens[head]  # type: ignore

        span_set = set((token.start for token in self.tokens))
        for token in self.tokens:
            head: int | None = token.get(Metadata.HEAD, None)
            if head is not None and head not in span_set:
                return self.owner.tokens[head]
        return None

    def detach(self) -> None:
        """Detach references and release embedding vectors."""
        self.embedding = None  # type:ignore
        self.metadata_json.clear()

    @property
    def head(self) -> TextAnnotation:
        """Return the internal syntactic head token for this span."""
        if self.type_ == AnnotationTypes.TOKEN:
            return self

        if not self.tokens:
            return self

        span_set = set((token.start for token in self.tokens))
        for token in self.tokens:
            head = token.get(Metadata.HEAD, None)
            if head is not None and (head not in span_set or head == token.start):
                return token
        return self.tokens[-1]

    @property
    def children(self) -> list[TextAnnotation]:
        """Return all direct syntactic dependency children of this token or span."""
        children: list[TextAnnotation] = []
        if self.type_ == AnnotationTypes.TOKEN:
            for token in self.sentence.tokens:
                if token[Metadata.HEAD] == self.start and token.id != self.id:
                    children.append(token)
        else:
            for token in self.tokens:
                children.extend(token.children)

        return children

    @property
    def subtree(self) -> list[TextAnnotation]:
        """Return all syntactic dependency descendants, ordered by token position."""
        out: set[TextAnnotation] = set()
        stack: list[TextAnnotation] = [self]
        visited: set[int] = set()

        while stack:
            node = stack.pop()
            if node.start not in visited:
                children = node.children
                out.update(children)
                visited.add(node.start)
                stack.extend(children)

        return sorted(out, key=lambda x: x.start)

    @property
    def sentence(self) -> TextAnnotation:
        """Return the primary sentence annotation enclosing this span."""
        if self.type_ == AnnotationTypes.SENTENCE:
            return self
        owner_sentences = self.owner.sentences
        if 0 <= self.sentence_index < len(owner_sentences):
            sent = owner_sentences[self.sentence_index]
            if sent.start <= self.start and sent.end >= self.end:
                return sent
        return super().sentence

    @property
    def coref(self) -> TextAnnotation:
        """Return the resolved antecedent coreference mention, or self if unlinked."""
        coref_id = self.get(Metadata.COREF)
        if coref_id is None:
            return self
        return self.owner.get_annotation(str(coref_id)) or self

    @property
    def sentence_id(self) -> str:
        """Return the identifier of the containing sentence annotation."""
        return self.sentence.id

    @property
    def lemma(self) -> str:
        """Return lowercased lemma string for this token or span."""
        lemma_str = self.get(Metadata.LEMMA, None)
        if lemma_str is None:
            if self.type_ == AnnotationTypes.TOKEN:
                return self.content.lower()
            lemma_str = " ".join(t.lemma for t in self.tokens)
        return lemma_str.lower()

    @property
    def is_stopword(self) -> bool:
        """Return True if this span represents a stopword."""
        v = self.get(Metadata.IS_STOPWORD, None)
        if v is not None:
            return v
        elif self.type_ == AnnotationTypes.TOKEN or self.type_ == AnnotationTypes.SENTENCE:
            return False

        return bool(self.tokens) and all(t.is_stopword for t in self.tokens)

    @property
    def mapping(self) -> str:
        """Format as `type:value` identifier string."""
        return f"{self.type_}:{self.value}".lower()

    @property
    def normalized(self) -> str:
        """Return uppercase text or resolved coreference string."""
        if self.type_ == AnnotationTypes.SENTENCE:
            return self.content.upper()
        return self.coref.content.upper()

    def previous_token(self) -> Optional[TextAnnotation]:
        """Return the token immediately preceding this span, or None if at beginning."""
        if self.start == 0:
            return None
        return self.owner.tokens[self.start - 1]

    def next_token(self) -> Optional[TextAnnotation]:
        """Return the token immediately following this span, or None if at end."""
        if self.end == len(self.owner.tokens):
            return None
        return self.owner.tokens[self.end]

    @property
    def cleaned(self) -> str:
        """Cleaned text representation: lowercased lemmas with stopwords removed."""
        return self.to_string(
            ignore_stopwords=True,
            lemmatize=True,
            lowercase=True,
        )


class Event(BaseModel):
    """Structured semantic event frame combining a predicate trigger and semantic arguments.

    Attributes:
        trigger: Predicate annotation (typically a verb or eventive noun).
        type_: Coarse event type or FrameNet/VerbNet frame category.
        agent: Entity or nominal performing the action.
        patient: Entity or nominal undergoing the action.
        complement: Clausal or prepositional complement of the event.
        time: Temporal entity or expression modifying the event.
        location: Spatial or geographic entity modifying the event.
    """

    trigger: TextAnnotation
    type_: str
    agent: TextAnnotation | None = Field(default=None)
    patient: TextAnnotation | None = Field(default=None)
    complement: TextAnnotation | None = Field(default=None)
    time: TextAnnotation | None = Field(default=None)
    location: TextAnnotation | None = Field(default=None)

    def __str__(self) -> str:
        return (
            f"Event(trigger={self.trigger}, type_={self.type_}, "
            f"agent={self.agent}, patient={self.patient}, complement={self.complement},"
            f"time={self.time}, location={self.location})"
        )
