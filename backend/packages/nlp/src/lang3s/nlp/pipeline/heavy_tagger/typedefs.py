"""Type definitions and task enumerations for the Heavy Tagger multitask system."""

import enum
from typing import List, Tuple, TypeAlias

# Multiclass prediction output: list of (predicted_class_name, confidence_score) per sentence
MultiClassResult: TypeAlias = List[Tuple[str | None, float]]

# Multilabel prediction output: list of ([predicted_labels], [confidence_scores]) per sentence
MultiLabelResult: TypeAlias = List[Tuple[List[str], list[float]]]

# Token-level sequence labeling output: list of [(entity_label, start_token, end_token)] per sentence
TokenLabelResult: TypeAlias = List[List[Tuple[str, int, int]]]

# Union of all possible transformer head decoding outputs
TransformerResult: TypeAlias = MultiClassResult | MultiLabelResult | TokenLabelResult


class TaskType(str, enum.Enum):
    """Supported prediction task types for multitask transformer heads."""

    SENTENCE = "sentence"
    SENTENCE_MULTILABEL = "sentence_multilabel"
    TOKEN = "token"

    def is_sentence_level(self) -> bool:
        """Return whether this task predicts at sentence level (multiclass or multilabel)."""
        return self.value == TaskType.SENTENCE_MULTILABEL or self.value == TaskType.SENTENCE

    def is_token(self) -> bool:
        """Return whether this task predicts token labels or spans."""
        return self.value == TaskType.TOKEN
