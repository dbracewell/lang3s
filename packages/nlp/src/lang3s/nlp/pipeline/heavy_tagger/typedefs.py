import enum
from typing import List, Tuple, TypeAlias

MultiClassResult: TypeAlias = List[Tuple[str | None, float]]
MultiLabelResult: TypeAlias = List[Tuple[List[str], list[float]]]
TokenLabelResult: TypeAlias = List[List[Tuple[str, int, int]]]
TransformerResult: TypeAlias = MultiClassResult | MultiLabelResult | TokenLabelResult


class TaskType(str, enum.Enum):
    """Supported sentence-level and token-level prediction tasks."""
    SENTENCE = "sentence"
    SENTENCE_MULTILABEL = "sentence_multilabel"
    TOKEN = "token"

    def is_sentence_level(self) -> bool:
        """Return whether this task predicts at sentence level."""
        return self.value == TaskType.SENTENCE_MULTILABEL or self.value == TaskType.SENTENCE

    def is_token(self) -> bool:
        """Return whether this task predicts token labels."""
        return self.value == TaskType.TOKEN
