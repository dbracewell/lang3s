import json
import os.path
import re
import threading

import numpy as np
import spacy
import spacy.tokens
import spacy.util
from spacy.language import Language
from spacy.tokens import Doc, Span
from spacy.util import filter_spans
from spacy_download import load_spacy

from lang3s.core import config
from lang3s.core.extra.typing import SingletonMeta
from lang3s.core.normalizers import normalize_url

from ..language import get_language
from ..schema import AnnotationTypes, Document, Metadata, TextAnnotation

SPACY_MODELS = {
    "en": "en_core_web_sm",
    "ja": "ja_core_news_sm",
    "es": "es_core_news_sm",
}

SPACY_DISABLED = {
    # "en": ["ner"],
}


@Language.factory("social_media_matcher")
class SocialMatcher:
    """spaCy component that recognizes social-media patterns."""
    def __init__(self, nlp, name):
        self.nlp = nlp
        self.tag_pattern = re.compile(r"(?u)(?<!\w)([#@])\w+")
        self.url_pattern = re.compile(r"(https?://\S+|www\.\S+)")

    def __call__(self, doc):
        matches = []

        # --- A. Find Hashtags and Mentions ---
        for match in self.tag_pattern.finditer(doc.text):
            start, end = match.span()
            span = doc.char_span(start, end, alignment_mode="expand")
            if span:
                label = "hashtag" if span.text.startswith("#") else "mention"
                span.label_ = label
                matches.append(span)

        # --- B. Find URLs ---
        for match in self.url_pattern.finditer(doc.text):
            start, end = match.span()
            span = doc.char_span(start, end, alignment_mode="expand")
            if span:
                span.label_ = "url"
                matches.append(span)

        # --- C. Update Entities ---
        # Filter duplicates and overwrite entities
        doc.ents = filter_spans(list(doc.ents) + matches)

        # --- D. Merge and Fix POS ---
        with doc.retokenize() as retokenizer:
            for ent in doc.ents:
                # We only want to touch our specific entities
                if ent.label_ in ["hashtag", "mention", "url"]:
                    # 1. Determine the correct POS tag
                    if ent.label_ == "url":
                        target_pos = "X"  # Universal Dependency for "Other"
                    else:
                        target_pos = "PROPN"  # Proper Noun for hashtags/mentions

                    # 2. Define the attributes to overwrite
                    attrs = {"POS": target_pos, "ENT_TYPE": ent.label_}

                    # 3. Merge and apply the POS tag
                    retokenizer.merge(ent, attrs=attrs)

        return doc


class CoreLanguageProcessor(metaclass=SingletonMeta):
    """Cache and provide language-specific spaCy pipelines."""
    def __init__(self):
        self._local = threading.local()
        self._load_lock = threading.Lock()

    @property
    def pipelines(self) -> dict[str, Language]:
        """Return the cached language pipelines."""
        if not hasattr(self._local, "pipelines"):
            self._local.pipelines = {}
        return self._local.pipelines

    def get_pipeline(self, language: str) -> Language:
        """Return or construct the spaCy pipeline for a language."""
        if language in self.pipelines:
            return self.pipelines[language]

        with self._load_lock:
            if language in self.pipelines:
                return self.pipelines[language]

            model_name = SPACY_MODELS.get(language, SPACY_MODELS["en"])
            if spacy.util.is_package(model_name):
                nlp = spacy.load(model_name, disable=SPACY_DISABLED.get(language, []))
            else:
                try:
                    nlp = load_spacy(model_name, disable=SPACY_DISABLED.get(language, []))
                except Exception as e:
                    raise RuntimeError(
                        f"SpaCy model '{model_name}' for language '{language}' is not installed. "
                        f"Run 'python -m lang3s.nlp download -l {language}' to install it."
                    ) from e

            custom_model_dir = os.path.join(config.models_dir, "spacy", language)
            custom_model_config = os.path.join(custom_model_dir, "config.json")
            if os.path.exists(custom_model_config):
                with open(custom_model_config) as fp:
                    lang_config = json.load(fp)
                custom_model = spacy.load(custom_model_dir)

                for pipe in lang_config.keys():
                    if pipe in nlp.pipe_names:
                        nlp.remove_pipe(pipe)

                for component, options in lang_config.items():
                    nlp.add_pipe(component, source=custom_model, **options)

            nlp.add_pipe("social_media_matcher", last=True)
            self.pipelines[language] = nlp

            return self.pipelines[language]


def core_nlp(language: str, texts: list[Document]):
    """Process documents with the spaCy pipeline for the specified language."""
    core = CoreLanguageProcessor()
    nlp = core.get_pipeline(language)

    with nlp.memory_zone():
        _core_nlp(nlp, texts)


def convert_to_lang3s(spacy_doc: Doc, lang3s_doc: Document):
    """Transfer spaCy tokens, sentences, and annotations into a Lang3s document."""
    all_mentions = []
    all_hashtags = []
    all_urls = []
    text = lang3s_doc.text
    text[Metadata.LANGUAGE] = spacy_doc.lang_

    sentences = {s.start: i for i, s in enumerate(spacy_doc.sents) if s.text.strip() != ""}
    if len(sentences) == 0:
        return
    for token in spacy_doc:
        metadata = {
            Metadata.HEAD: token.head.i,
            Metadata.RELATION: token.dep_,
            Metadata.LEMMA: token.lemma_,
            Metadata.TAG: token.tag_,
            Metadata.START_CHAR: token.idx,
            Metadata.END_CHAR: token.idx + len(token.text),
            Metadata.IS_STOPWORD: is_token_stopword(token),
        }

        if token.ent_type_:
            metadata[Metadata.ENT_TYPE] = token.ent_type_

        gender_feats = token.morph.get("Gender", None)
        if gender_feats:
            metadata[Metadata.GENDER] = gender_feats[0]

        number_feats = token.morph.get("Number", None)
        if number_feats:
            metadata[Metadata.NUMBER] = number_feats[0]

        person_feats = token.morph.get("Person", None)
        if person_feats:
            metadata[Metadata.PERSON] = person_feats[0]

        pron_type_feats = token.morph.get("PronType", None)
        if pron_type_feats:
            metadata[Metadata.PRON_TYPE] = pron_type_feats[0]

        reflex_feats = token.morph.get("Reflex", None)
        if reflex_feats:
            metadata[Metadata.REFLEX] = reflex_feats[0]

        case_feats = token.morph.get("Case", None)
        if case_feats:
            metadata[Metadata.CASE] = case_feats[0]

        poss_feats = token.morph.get("Poss", None)
        if poss_feats:
            metadata[Metadata.POSS] = poss_feats[0]

        text.add_annotation(
            start=token.i,
            end=token.i + 1,
            content=token.text,
            type_=AnnotationTypes.TOKEN.value,
            value=token.pos_,
            sentence_index=sentences[token.sent.start],
            source="core",
            embedding=None,
            metadata_json=metadata,
        )

    sentence_annotations = []
    for sentence in spacy_doc.sents:
        if sentence.text.strip() == "":
            continue
        sentence_annotations.append(
            text.add_annotation(
                start=sentence.start,
                end=sentence.end,
                sentence_index=sentences[sentence.start],
                content=sentence.text,
                type_=AnnotationTypes.SENTENCE.value,
                value=sentence.lemma_,
                source="core",
                metadata_json={
                    Metadata.IS_STOPWORD.value: is_sentence_junk(sentence),
                },
            )
        )

    compute_sentence_weight(sentence_annotations)

    entity_map: dict[int, TextAnnotation] = {}
    entity: Span
    if lang3s_doc.language != "en":
        for entity in spacy_doc.ents:
            label = entity.label_

            if get_language(lang3s_doc.language).is_person_pronoun(entity) and entity.text != "US":
                label = "PERSON"

            metadata = {Metadata.LEMMA.value: entity.lemma_}
            if label == "hashtag":
                metadata["hashtag"] = entity.text[1:]
                all_hashtags.append(entity.text[1:])
            if label == "mention":
                metadata["mention"] = entity.text[1:]
                all_mentions.append(entity.text[1:])
            if label == "url":
                metadata["url"] = normalize_url(entity.text)
                all_urls.append(metadata["url"])

            annotation_type = AnnotationTypes.ENTITY.value
            annotation = text.add_annotation(
                start=entity.start,
                end=entity.end,
                content=entity.text,
                sentence_index=sentences[entity.sent.start],
                type_=annotation_type,
                source="core",
                value=label,
                metadata_json=metadata,
            )
            entity_map[entity.start] = annotation

    try:
        for chunk in spacy_doc.noun_chunks:
            text.add_annotation(
                start=chunk.start,
                end=chunk.end,
                sentence_index=sentences[chunk.sent.start],
                content=chunk.text,
                source="core",
                type_=AnnotationTypes.NOUN_CHUNK.value,
                value="NP",
                metadata_json={Metadata.LEMMA.value: chunk.lemma_},
            )
    except NotImplementedError:
        pass
    finally:
        del spacy_doc

    if all_mentions:
        lang3s_doc["mentions"] = all_mentions
    if all_hashtags:
        lang3s_doc["hashtags"] = all_hashtags
    if all_urls:
        lang3s_doc["urls"] = all_urls


def _core_nlp(
    nlp: Language,
    docs: list[Document],
):
    spacy_docs = nlp.pipe((doc.text.content for doc in docs))

    for lang3s_doc, spacy_doc in zip(docs, spacy_docs):
        convert_to_lang3s(spacy_doc, lang3s_doc)

    del spacy_docs


def is_token_stopword(token: spacy.tokens.Token) -> bool:
    """Identify stopwords, punctuation, numbers, brackets, and currency tokens."""
    return token.is_stop or token.is_bracket or token.is_digit or token.is_currency or token.is_punct or token.like_num


def is_sentence_junk(sentence: spacy.tokens.span.Span) -> bool:
    """Identify sentences without verbs or with too little substantive content."""
    has_verb = any(t.pos_ == "VERB" or t.pos_ == "AUX" for t in sentence)

    if not has_verb:
        return True

    stopwords = sum([1 for t in sentence if is_token_stopword(t) and t.pos_ != "VERB"])
    if stopwords / len(sentence) >= 0.90 or (len(sentence) - stopwords <= 3):
        return True

    return False


def compute_sentence_weight(
    sentences: list[TextAnnotation],
    positional_decay: float = 0.5,
):
    """Assign a weight of one to each supplied sentence."""
    num_sentences = len(sentences)
    if num_sentences == 0:
        raise ValueError("No sentences provided")

    normalized_sentences = ["" for s in sentences]
    combined_weights = np.ones(len(normalized_sentences))

    for weight, sentence in zip(combined_weights, sentences):
        sentence[Metadata.WEIGHT.value] = weight
