from __future__ import annotations

import abc
import itertools
import weakref
from collections import defaultdict
from collections.abc import Iterable
from typing import Any, Optional

import numpy as np
import shortuuid
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from lang3s.core import config
from lang3s.core.extra.collections import binary_search
from lang3s.nlp.language import get_language

from .annotation_types import AnnotationTypes
from .metadata import Metadata
from .validator import NumpyArray


def _token_offset_match(target: int, low: int, high: int) -> int:
    if low <= target < high:
        return 0
    return -1 if target < low else 1


def start_end_key(a) -> tuple[int, int]:
    """Return the start and end offsets as a sorting key."""
    return a.start, a.end


class Document(BaseModel):
    """A text document with an identifier, title, and metadata."""
    model_config = ConfigDict(from_attributes=True)
    text: Text
    title: str
    id: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)

    def __contains__(self, item: str):
        return item in self.metadata_json

    def __setitem__(self, key: str, value: Any):
        self.metadata_json[key] = value

    def __delitem__(self, key: str):
        if key in self.metadata_json:
            del self.metadata_json[key]

    def __getitem__(self, key: str):
        return self.metadata_json.get(key, None)

    def __str__(self):
        return f"Document(id={self.id}, title={self.title})"

    def __repr__(self):
        return f"Document(id={self.id}, title={self.title})"

    def get(self, key: str, default: Any = None) -> Any:
        """Return metadata for a key, or the supplied default."""
        return self.metadata_json.get(key, default)

    @model_validator(mode="after")
    def wire_up_children(self) -> Document:
        """Attach weak document references to the text and its annotations."""
        self.text.document_ref = weakref.ref(self)
        for annotation in self.text.annotations:
            annotation.document_ref = weakref.ref(self)
        return self

    def __setstate__(self, state: dict[str, Any]) -> None:
        super().__setstate__(state)
        self.wire_up_children()  # type:ignore

    @property
    def language(self) -> str:
        """Return the document language code, defaulting to English."""
        return self.metadata_json.get("language", "en")

    # @staticmethod
    # def from_database(document: DocumentModel):
    #     text: Text = Text(
    #         id=document.text.id,
    #         document_id=document.text.document_id,
    #         content=document.text.content,
    #         embedding=document.text.embedding.to_numpy(),
    #         metadata_json=document.text.metadata_json,
    #         end=0,
    #         start=0,
    #     )
    #     new_doc = Document(
    #         id=document.id,
    #         title=document.title,
    #         metadata_json=document.metadata_json,
    #         text=text,
    #     )
    #     text.document_ref = weakref.ref(new_doc)
    #     for ta_model in document.text.annotations:
    #         text.add_annotation(
    #             id=ta_model.id,
    #             start=ta_model.start,
    #             end=ta_model.end,
    #             embedding=ta_model.embedding.to_numpy(),
    #             metadata_json=ta_model.metadata_json,
    #             content=ta_model.content,
    #             value=ta_model.value,
    #             type_=ta_model.type_,
    #             source=ta_model.source,
    #             sentence_index=ta_model.sentence_index,
    #         )
    #     return new_doc

    @staticmethod
    def create_text_document(
        *,
        document_id: str,
        document_title: str,
        document_metadata: dict[str, Any] | None = None,
        text_content: str,
        text_metadata: dict[str, Any] | None = None,
    ) -> Document:
        """Construct a document containing a new text object."""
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

    # def to_database(self) -> DocumentModel:
    #     text = TextModel(
    #         **self.text.model_dump(
    #             exclude_unset=True,
    #             exclude={"start", "end"},
    #         )
    #     )
    #     for annotation in self.text.annotations:
    #         text.annotations.append(
    #             TextAnnotationModel(
    #                 **annotation.model_dump(exclude_unset=True),
    #                 cleaned=annotation.cleaned,
    #                 normalized=annotation.normalized,
    #                 mapping=annotation.mapping,
    #                 sentence_id=annotation.sentence_id,
    #                 is_stopword=annotation.is_stopword,
    #             )
    #         )
    #     # Make the tokens at the end to avoid foreign-key violations
    #     text.annotations.sort(key=lambda x: 999 if x.type_ == "token" else 0)
    #     return DocumentModel(
    #         id=self.id,
    #         title=self.title,
    #         metadata_json=self.metadata_json,
    #         text=text,
    #     )

    def detach(self):
        """Clear the object’s attached data and references as implemented by its type."""
        if self.text is not None:
            self.text.detach()
            del self.text
        self.text = None  # type: ignore
        self.metadata_json.clear()


class TextObject(BaseModel, metaclass=abc.ABCMeta):
    """Base class for document text and spans with token-based offsets."""
    model_config = ConfigDict(arbitrary_types_allowed=True, from_attributes=True)
    id: str = Field(default_factory=lambda: str(shortuuid.uuid()))
    start: int
    end: int
    content: str
    document_id: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)

    document_ref: Optional[weakref.ReferenceType[Document]] = Field(default=None, exclude=True)

    def __getstate__(self) -> dict[str, Any]:
        state = super().__getstate__().copy()
        d_dict = state["__dict__"].copy()
        d_dict["document_ref"] = None
        state["__dict__"] = d_dict
        return state

    @property
    def owner(self) -> Text:
        """Return the text object that owns this object."""
        return self.document.text

    @property
    def document(self) -> Document:
        """Return the document associated with this text object."""
        if self.document_ref is not None:
            owner_obj = self.document_ref()
            if owner_obj is not None:
                return owner_obj
        raise AttributeError("Document reference not found.")

    def __str__(self):
        return self.content

    def __repr__(self):
        return self.content

    def __hash__(self):
        return hash(self.id)

    def __contains__(self, item: str):
        return item in self.metadata_json

    def __setitem__(self, key: str, value: Any):
        self.metadata_json[key] = value

    def __delitem__(self, key: str):
        if key in self.metadata_json:
            del self.metadata_json[key]

    def __getitem__(self, key: str):
        return self.metadata_json.get(key, None)

    def get(self, key: str, default: Any = None) -> Any:
        """Return metadata for a key, or the supplied default."""
        return self.metadata_json.get(key, default)

    @property
    def tokens(self) -> list[TextAnnotation]:
        """Return token annotations associated with this text or span."""
        return self.annotations_of_type(AnnotationTypes.TOKEN)

    @property
    def sentences(self) -> list[TextAnnotation]:
        """Return sentence annotations associated with this text or span."""
        return self.annotations_of_type(AnnotationTypes.SENTENCE)

    @property
    def sentence(self) -> TextAnnotation:
        """Return the associated sentence annotation."""
        sentences = self.annotations_of_type(AnnotationTypes.SENTENCE)
        if len(sentences) == 0:
            raise RuntimeError("No sentences found")
        return sentences[0]

    @property
    @abc.abstractmethod
    def is_stopword(self) -> bool:
        """Return whether this text object is treated as a stopword."""
        raise NotImplementedError()

    @property
    @abc.abstractmethod
    def lemma(self) -> str:
        """Return the lemma for this text object."""
        raise NotImplementedError()

    @property
    def entities(self) -> list[TextAnnotation]:
        """Return entity annotations associated with this object."""
        return self.annotations_of_type(AnnotationTypes.ENTITY)

    @property
    def noun_chunks(self) -> list[TextAnnotation]:
        """Return noun chunk annotations associated with this object."""
        return self.annotations_of_type(AnnotationTypes.NOUN_CHUNK)

    @abc.abstractmethod
    def annotations_of_type(self, annotation_type: str) -> list[TextAnnotation]:
        """Return associated annotations of the specified type."""
        raise NotImplementedError()

    def interleave(self, annotation_type: str) -> list[TextAnnotation]:
        """
        Extremely optimized version of Python’s interleave method.
        Merges sorted tokens + sorted annotations of a given type.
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

            tok = toks[ti]
            ann = anns[ai]

            if ann.start <= tok.start:
                out.append(ann)
                ai += 1
                # skip tokens covered by annotation
                while ti < nt and toks[ti].start < ann.end:
                    ti += 1
            else:
                out.append(tok)
                ti += 1

        return out

    def overlaps(self, other: TextObject, ignore_document_id=False) -> bool:
        """Check whether token spans overlap, optionally ignoring document identity."""
        if not ignore_document_id and self.document_id != other.document_id:
            return False
        return self.start < other.end and self.end > other.start

    def to_string(
        self,
        *,
        ignore_stopwords: bool = False,
        lemmatize: bool = True,
        lowercase: bool = True,
    ):
        """Join token text or lemmas, optionally filtering stopwords and lowercasing."""
        output = []
        for token in self.tokens:  # type:ignore
            token_str = token.content
            if ignore_stopwords and token.is_stopword:
                continue
            if lemmatize:
                token_str = token[Metadata.LEMMA]
            if lowercase:
                token_str = token_str.lower()
            output.append(token_str)
        return " ".join(output)

    @property
    def frames(self) -> list[Event]:
        """Build event frames from event annotations and their argument references."""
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
    """Document text and its collection of annotations."""
    model_config = ConfigDict(arbitrary_types_allowed=True, from_attributes=True)
    embedding: NumpyArray = Field(default_factory=lambda: np.zeros(config.semantic_embedding_dimension))
    annotations: list[TextAnnotation] = Field(default_factory=list)
    _tokens: list[TextAnnotation] = PrivateAttr(default_factory=list)
    _sentences: list[TextAnnotation] = PrivateAttr(default_factory=list)

    def create_span(
        self,
        start: int,
        end: int,
        source: str,
        type_: str = "span",
        value: str = "",
        metadata_json: dict[str, Any] | None = None,
    ) -> TextAnnotation:
        """
        Create a new span annotation covering tokens[start:end].
        Span is NOT automatically added to self.annotations.
        """
        span_tokens = self.tokens[start:end]
        return TextAnnotation(
            id=shortuuid.uuid(),
            start=start,
            end=end,
            content=self.content[span_tokens[0]["start_char"] : span_tokens[-1]["end_char"]],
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
        """
        Create a new span annotation covering tokens[start:end].
        Span is NOT automatically added to self.annotations.
        """
        start = min(annotations, key=lambda x: (x.start, -x.end)).start
        end = max(annotations, key=lambda x: x.end).end
        span_tokens = self.tokens[start:end]
        return TextAnnotation(
            id=shortuuid.uuid(),
            start=start,
            end=end,
            content=self.content[span_tokens[0]["start_char"] : span_tokens[-1]["end_char"]],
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
        """Create and attach an annotation to the text."""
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
        """Return token annotations associated with this text or span."""
        if not self._tokens:
            self._tokens = [annotation for annotation in self.annotations if annotation.type_ == AnnotationTypes.TOKEN]
        return self._tokens

    @property
    def sentences(self) -> list[TextAnnotation]:
        """Return sentence annotations associated with this text or span."""
        if not self._sentences:
            self._sentences = [
                annotation for annotation in self.annotations if annotation.type_ == AnnotationTypes.SENTENCE
            ]
        return self._sentences

    @property
    def sentence(self) -> TextAnnotation:
        """Return the associated sentence annotation."""
        return self.sentences[0]

    def get_annotation(self, annotation_id: str | None) -> "TextAnnotation | None":
        """
        Return the first annotation (token, sentence, or other) with the given id.
        """
        if not annotation_id:
            return None
        for a in self.annotations:
            if a.id == annotation_id:
                return a
        return None

    @property
    def is_stopword(self) -> bool:
        """Return whether this text object is treated as a stopword."""
        return False

    @property
    def owner(self) -> Text:
        """Return the text object that owns this object."""
        return self

    @property
    def lemma(self) -> str:
        """Return the lemma for this text object."""
        return " ".join(t.lemma for t in self.tokens)

    def annotations_of_type(self, annotation_type: str) -> list[TextAnnotation]:
        """Return associated annotations of the specified type."""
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
        """Remove annotations matching any supplied source or type and clear caches."""
        source_set = set(sources or [])
        types_set = set(types or [])
        remaining: list[TextAnnotation] = []
        for ann in self.annotations:
            if ann.source in source_set or ann.type_ in types_set:
                ann.detach()
                del ann
            else:
                remaining.append(ann)
        self.annotations = remaining
        self._tokens.clear()
        self._sentences.clear()
        for ann in self.annotations:
            ann._annotations = defaultdict(list)  # pyright: ignore[reportPrivateUsage]
            ann._tokens = []  # pyright: ignore[reportPrivateUsage]

    def detach(self):
        """Clear the object’s attached data and references as implemented by its type."""
        for annotation in self.annotations:
            annotation.detach()
            del annotation
        self._tokens.clear()
        self._sentences.clear()
        self.annotations.clear()
        self.embedding = None  # type:ignore
        self.metadata_json.clear()

    def tag_data(self):
        """Return cached sentences, their tokens, and token strings."""
        sentences = []
        tokens = []
        token_strs = []

        for sent in self._sentences:
            sentences.append(sent)
            tokens.append(sent.tokens)
            token_strs.append([tok.text for tok in sent.tokens])  # type: ignore

        return sentences, tokens, token_strs

    def get_token_for_char_offset(self, char_offset: int) -> TextAnnotation:
        """Find a token using its character offsets; a missing match selects the last token."""
        def match_fn(token):
            return _token_offset_match(char_offset, token["start_char"], token["end_char"])

        index = binary_search(
            self.tokens,
            match_fn,
        )
        return self.tokens[index]

    def clear_cache(self):
        """Clear cached annotation relationships."""
        for ann in self.annotations:
            ann._tokens = []  # pyright: ignore[reportPrivateUsage]
            ann._annotations = defaultdict(list)  # pyright: ignore[reportPrivateUsage]

    def attach_annotation(
        self,
        annotation: TextAnnotation,
        mark_dirty: bool = False,
    ) -> TextAnnotation:
        """
        Attach an existing TextAnnotation if not already present.
        """
        if annotation is None:
            return annotation

        if any((a.id == annotation.id for a in self.annotations)):
            return annotation

        self.annotations.append(annotation)
        if annotation.type_ == AnnotationTypes.TOKEN:
            self._tokens.append(annotation)
            self.end = len(self._tokens)
        elif annotation.type_ == AnnotationTypes.SENTENCE:
            self._sentences.append(annotation)

        if mark_dirty:
            for token in annotation.tokens:
                token.clear_cache()

        return annotation

    def find(self, text: str, start: int = 0):
        """Find matching text and return the corresponding span."""
        try:
            index = self.content.index(text, start)
            start_token = self.get_token_for_char_offset(index)
            end_token = self.get_token_for_char_offset(index + len(text) + 1)
            return self.create_span(
                start_token.start,
                end_token.end,
                "find",
                "span",
                metadata_json={"SEARCH": text},
            )
        except ValueError:
            return None

    def get_annotation_sources(self):
        """Return the annotation sources represented in the text."""
        sources = set()
        sources.add(self._tokens[0].source)
        for a in self.annotations:
            sources.add(a.source)
        return sources


class TextAnnotation(TextObject):
    """A typed, token-indexed span and its associated metadata."""
    model_config = ConfigDict(arbitrary_types_allowed=True, from_attributes=True)
    start: int
    end: int
    sentence_index: int
    type_: str
    value: str
    source: str

    _tokens: list[TextAnnotation] = PrivateAttr(default_factory=list)
    _annotations: dict[str, list[TextAnnotation]] = PrivateAttr(default_factory=dict)

    embedding: NumpyArray = Field(default_factory=lambda: np.zeros(config.semantic_embedding_dimension))

    def __hash__(self):
        return hash(self.id)

    def __ensure_tokens(self):
        if not self._tokens:
            self._tokens = []
            self._tokens.extend(self.owner.tokens[self.start : self.end])

    def __ensure_annotations(self):
        if not self._annotations:
            self._annotations = defaultdict(list)
            owner = self.owner
            for annotation in sorted(owner.annotations, key=start_end_key):
                if self.overlaps(annotation):
                    self._annotations[annotation.type_].append(annotation)

    @property
    def annotations(self) -> list[TextAnnotation]:
        """Return annotations overlapping this span."""
        self.__ensure_annotations()
        return list(itertools.chain.from_iterable((self._annotations.values())))

    @property
    def tokens(self) -> list[TextAnnotation]:
        """Return token annotations associated with this text or span."""
        if self.type_ == AnnotationTypes.TOKEN:
            return [self]
        self.__ensure_tokens()
        return self._tokens

    def annotations_of_type(self, annotation_type: str) -> list[TextAnnotation]:
        """Return associated annotations of the specified type."""
        if annotation_type == AnnotationTypes.TOKEN:
            return self.tokens
        self.__ensure_annotations()
        return self._annotations.get(annotation_type, [])

    def clear_cache(self):
        """Clear cached annotation relationships."""
        if self.type_ == AnnotationTypes.TOKEN:
            if self._annotations:
                prev_annotations = self._annotations
                self._annotations = defaultdict(list)
                for other in itertools.chain.from_iterable(prev_annotations.values()):
                    if other is not self:
                        other.clear_cache()
        self._tokens = []
        self._annotations = defaultdict(list)

    def text_with_coref(self):

        """Render tokens with coreference replacements and language-dependent spacing."""
        parts = ""
        last_start = self.tokens[0]["start_char"]
        need_whitespace = get_language(self.document.language).uses_whitespace
        for token in self.tokens:
            coref = token.coref
            if need_whitespace:
                parts += " " * (token["start_char"] - last_start)  # pyright: ignore[reportOptionalOperand]
                last_start = token["end_char"]
            parts += coref.content

        return parts.strip()

    @property
    def is_eventive(self):
        """Return whether agent or patient metadata is present."""
        return self.get(Metadata.AGENT) is not None or self.get(Metadata.PATIENT) is not None

    @property
    def dep(self):
        """Return the dependency relation, falling back to ROOT."""
        if self.type_ == AnnotationTypes.TOKEN:
            return self.get(Metadata.RELATION, "ROOT")
        parent = self.parent
        if parent is None:
            return "ROOT"
        return parent.get(Metadata.RELATION, "ROOT")

    @property
    def parent(self) -> Optional[TextAnnotation]:
        """Return the dependency parent token, if available."""
        if self.type_ == AnnotationTypes.TOKEN:
            head: int | None = self.get(Metadata.HEAD, None)  # pyright: ignore[reportRedeclaration]
            if head is None or head == self.start:
                return None
            return self.owner.tokens[head]  # type: ignore

        span_set = set((token.start for token in self.tokens))
        for token in self.tokens:
            head: int | None = token.get(Metadata.HEAD, None)
            if head is not None and (head not in span_set or head == token.start):
                return self.owner.tokens[head]
        return None

    def detach(self):
        """Clear the object’s attached data and references as implemented by its type."""
        self.embedding = None  # type:ignore
        self.metadata_json.clear()

    @property
    def head(self) -> TextAnnotation:
        """Return the dependency head token within this span."""
        if self.type_ == AnnotationTypes.TOKEN:
            return self

        span_set = set((token.start for token in self.tokens))
        for token in self.tokens:
            head = token.get(Metadata.HEAD, None)
            if head is not None and (head not in span_set or head == token.start):
                return token
        return self.tokens[-1]

    @property
    def children(self) -> list[TextAnnotation]:
        """Return dependency children of this token or span."""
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
        """Return dependency descendants sorted by token position."""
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
    def coref(self) -> TextAnnotation:
        """Return the referenced coreference annotation, or this annotation if unavailable."""
        coref_id = self.get(Metadata.COREF)
        if coref_id is None:
            return self
        for ann in self.owner.annotations:
            if ann.id == coref_id:
                return ann
        return self

    @property
    def sentence_id(self) -> str:
        """Return the identifier of the containing sentence."""
        return self.sentence.id

    @property
    def lemma(self) -> str:
        """Return the lemma for this text object."""
        lemma_str = self.get(Metadata.LEMMA, None)
        if lemma_str is None:
            if self.type_ == AnnotationTypes.TOKEN:
                return self.content.lower()
            lemma_str = " ".join(t.lemma for t in self.tokens)
        return lemma_str.lower()

    @property
    def is_stopword(self) -> bool:
        """Return whether this text object is treated as a stopword."""
        v = self.get(Metadata.IS_STOPWORD, None)
        if v is not None:
            return v
        elif self.type_ == AnnotationTypes.TOKEN or self.type_ == AnnotationTypes.SENTENCE:
            return False

        return all(t.is_stopword for t in self.tokens)

    @property
    def mapping(self) -> str:
        """Return the annotation type and value as a mapping string."""
        return f"{self.type_}:{self.value}"

    @property
    def normalized(self) -> str:
        """Return uppercase sentence text or uppercase coreference text."""
        if self.type_ == AnnotationTypes.SENTENCE:
            return self.content.upper()
        return self.coref.content.upper()

    def previous_token(self) -> Optional[TextAnnotation]:
        """Return the token immediately before this span, if any."""
        if self.start == 0:
            return None
        return self.owner.tokens[self.start - 1]

    def next_token(self) -> Optional[TextAnnotation]:
        """Return the token immediately after this span, if any."""
        if self.end == len(self.owner.tokens):
            return None
        return self.owner.tokens[self.end]

    @property
    def cleaned(self) -> str:
        """Return lowercased lemmas with stopwords removed."""
        return self.to_string(
            ignore_stopwords=True,
            lemmatize=True,
            lowercase=True,
        )


class Event(BaseModel):
    """An event trigger and its optional participant and context annotations."""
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
