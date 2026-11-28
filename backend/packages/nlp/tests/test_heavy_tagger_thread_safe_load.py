"""Story 036: heavy-tagger task heads are fully loaded before any thread uses them.

Every test uses a tiny fake head (a single ``nn.Linear``) patched into ``task.py`` in place of the real
token and sentence heads, with state dicts saved to ``tmp_path``. No model is downloaded and no GPU is used.
"""

from __future__ import annotations

import ast
import inspect
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import torch
import torch.nn as nn

from lang3s.core import config
from lang3s.nlp.embedding import EmbeddingResult, SentenceTokenMapping
from lang3s.nlp.pipeline.heavy_tagger import task as task_module
from lang3s.nlp.pipeline.heavy_tagger.multi_task_transformer import MultiTaskTransformer
from lang3s.nlp.pipeline.heavy_tagger.task import Task
from lang3s.nlp.pipeline.heavy_tagger.task_registry import TaskRegistry
from lang3s.nlp.pipeline.heavy_tagger.typedefs import TaskType

HIDDEN = 4
SAVED_VALUE = 0.5
NLP_SRC = Path(task_module.__file__).resolve().parents[2]


class FakeHead(nn.Module):
    """Tiny stand-in for the token and sentence heads that records ``to`` and ``eval`` calls."""

    def __init__(self, hidden_size: int, num_labels: int, **_: Any) -> None:
        super().__init__()
        self.linear = nn.Linear(hidden_size, num_labels)
        self.to_calls: list[tuple[Any, ...]] = []
        self.eval_calls = 0

    def to(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        self.to_calls.append(args + tuple(kwargs.values()))
        return super().to(*args, **kwargs)

    def eval(self) -> Any:  # type: ignore[override]
        self.eval_calls += 1
        return super().eval()

    def forward(self, hidden: torch.Tensor, mask: torch.Tensor | None = None, return_logits: bool = True):
        return self.linear(hidden)


@pytest.fixture(autouse=True)
def fake_heads(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(task_module, "TokenClassificationHead", FakeHead)
    monkeypatch.setattr(task_module, "SentenceClassificationHead", FakeHead)
    monkeypatch.setattr(config, "token_embedding_dimension", HIDDEN)
    monkeypatch.setattr(config, "semantic_embedding_dimension", HIDDEN)
    monkeypatch.setattr(config, "tagger_inference_device", "cpu")
    monkeypatch.setattr(config, "root_dir", tmp_path)


def make_task(name: str = "clf", task_type: TaskType = TaskType.SENTENCE) -> Task:
    return Task.model_validate(
        {
            "name": name,
            "type": task_type.value,
            "annotation_type": "category",
            "label2id": {"O": 0, "B-X": 1, "I-X": 2} if task_type == TaskType.TOKEN else {"a": 0, "b": 1},
            "params": {"dropout": 0.1},
        }
    )


def save_head(task: Task, directory: Path, value: float = SAVED_VALUE) -> Path:
    """Save a fake head whose parameters all equal ``value`` to ``directory/<name>_head.pt``."""
    directory.mkdir(parents=True, exist_ok=True)
    head = FakeHead(HIDDEN, len(task.label2id))
    with torch.no_grad():
        for param in head.parameters():
            param.fill_(value)
    file = directory / f"{task.name}_head.pt"
    torch.save(head.state_dict(), file)
    return file


def has_saved_weights(head: nn.Module | None, value: float = SAVED_VALUE) -> bool:
    if head is None:
        return False
    return all(torch.all(p == value).item() for p in head.parameters())


def new_registry() -> TaskRegistry:
    """Build a fresh, non-singleton TaskRegistry so tests don't share state."""
    registry = TaskRegistry.__new__(TaskRegistry)
    registry.__init__()
    return registry


def adapter_dir(name: str) -> Path:
    return config.adapters_dir / name


# ---------------------------------------------------------------------------------------------------------------
# AC1: load_model_head builds and loads into a local, then assigns self.head
# ---------------------------------------------------------------------------------------------------------------


def test_load_model_head_assigns_head_only_after_state_dict_is_loaded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    task = make_task()
    save_head(task, tmp_path)
    real_load = torch.load
    head_during_load: list[Any] = []

    def spy_load(*args: Any, **kwargs: Any) -> Any:
        head_during_load.append(task.head)
        return real_load(*args, **kwargs)

    monkeypatch.setattr(task_module.torch, "load", spy_load)

    returned = task.load_model_head(tmp_path)

    assert head_during_load == [None], "task.head must not be assigned before its state dict is loaded"
    assert task.head is returned
    assert has_saved_weights(task.head)
    assert task.head.training is False


def test_load_model_head_token_task_loads_saved_weights(tmp_path: Path) -> None:
    task = make_task("chunks", TaskType.TOKEN)
    save_head(task, tmp_path, value=0.25)

    task.load_model_head(tmp_path)

    assert has_saved_weights(task.head, value=0.25)


def _observing_head_class(task_ref: list[Task], seen: dict[str, list[bool]], fail_on: str | None = None) -> type:
    """FakeHead subclass that records whether ``task.head is None`` while each load step runs."""

    class ObservingHead(FakeHead):
        def _observe(self, step: str) -> None:
            seen.setdefault(step, []).append(task_ref[0].head is None)
            if fail_on == step:
                raise RuntimeError(f"{step} failed")

        def load_state_dict(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
            self._observe("load_state_dict")
            return super().load_state_dict(*args, **kwargs)

        def to(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
            self._observe("to")
            return super().to(*args, **kwargs)

        def eval(self) -> Any:  # type: ignore[override]
            self._observe("eval")
            return super().eval()

    return ObservingHead


def test_load_model_head_publishes_head_only_after_state_dict_device_and_eval(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    task = make_task()
    save_head(task, tmp_path)
    seen: dict[str, list[bool]] = {}
    monkeypatch.setattr(task_module, "SentenceClassificationHead", _observing_head_class([task], seen))

    head = task.load_model_head(tmp_path, device="cpu")

    assert seen.get("load_state_dict") == [True], "task.head must be None while load_state_dict runs"
    assert seen.get("to") == [True], "task.head must be None while the head is moved to the device"
    assert seen.get("eval") == [True], "task.head must be None while eval() runs"
    assert task.head is head
    assert has_saved_weights(head)


@pytest.mark.parametrize("step", ["to", "eval"])
def test_load_model_head_device_or_eval_failure_propagates_and_head_stays_none(
    step: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    task = make_task()
    save_head(task, tmp_path)
    seen: dict[str, list[bool]] = {}
    monkeypatch.setattr(task_module, "SentenceClassificationHead", _observing_head_class([task], seen, fail_on=step))

    with pytest.raises(RuntimeError, match=f"{step} failed"):
        task.load_model_head(tmp_path, device="cpu")

    assert task.head is None


# ---------------------------------------------------------------------------------------------------------------
# AC3: a failed load leaves task.head as None and the error reaches the caller
# ---------------------------------------------------------------------------------------------------------------


def test_load_model_head_missing_file_leaves_head_none(tmp_path: Path) -> None:
    task = make_task()

    with pytest.raises(FileNotFoundError):
        task.load_model_head(tmp_path)

    assert task.head is None


def test_load_model_head_mismatched_state_dict_leaves_head_none(tmp_path: Path) -> None:
    task = make_task()
    wrong = nn.Linear(HIDDEN + 3, 7)
    torch.save(wrong.state_dict(), tmp_path / f"{task.name}_head.pt")

    with pytest.raises(RuntimeError):
        task.load_model_head(tmp_path)

    assert task.head is None


def test_load_model_head_torch_load_error_propagates_and_head_stays_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    task = make_task()
    save_head(task, tmp_path)

    class CorruptHeadError(Exception):
        pass

    def broken_load(*args: Any, **kwargs: Any) -> Any:
        raise CorruptHeadError("corrupt")

    monkeypatch.setattr(task_module.torch, "load", broken_load)

    with pytest.raises(CorruptHeadError):
        task.load_model_head(tmp_path)

    assert task.head is None


def test_registry_load_task_failure_leaves_head_none_and_retry_succeeds() -> None:
    registry = new_registry()
    task = registry.register_task(make_task())
    adapter_dir(task.name).mkdir(parents=True)

    with pytest.raises(FileNotFoundError):
        registry.load_task(task.name)
    assert task.head is None

    save_head(task, adapter_dir(task.name))
    loaded = registry.load_task(task.name)

    assert loaded is task
    assert has_saved_weights(task.head)


def test_registry_load_task_missing_adapter_dir_raises_and_head_stays_none() -> None:
    registry = new_registry()
    task = registry.register_task(make_task())

    with pytest.raises(ValueError):
        registry.load_task(task.name)
    assert task.head is None


# ---------------------------------------------------------------------------------------------------------------
# AC2: load_task loads each task at most once under a lock
# ---------------------------------------------------------------------------------------------------------------


def test_concurrent_load_task_loads_once_and_every_thread_sees_loaded_head(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = new_registry()
    task = registry.register_task(make_task())
    save_head(task, adapter_dir(task.name))

    real_load = torch.load
    load_calls: list[int] = []
    calls_lock = threading.Lock()

    def slow_load(*args: Any, **kwargs: Any) -> Any:
        with calls_lock:
            load_calls.append(threading.get_ident())
        time.sleep(0.2)
        return real_load(*args, **kwargs)

    monkeypatch.setattr(task_module.torch, "load", slow_load)

    n_threads = 8
    barrier = threading.Barrier(n_threads)
    results: list[tuple[Task, nn.Module | None, bool]] = []
    errors: list[BaseException] = []
    results_lock = threading.Lock()

    def worker() -> None:
        try:
            barrier.wait(timeout=5)
            got = registry.load_task(task.name)
            head = got.head
            loaded = has_saved_weights(head)
            with results_lock:
                results.append((got, head, loaded))
        except BaseException as exc:  # pragma: no cover - surfaced by the assertion below
            with results_lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not any(t.is_alive() for t in threads), "load_task threads did not finish"
    assert errors == []
    assert len(results) == n_threads
    assert len(load_calls) == 1, f"expected one load, got {len(load_calls)}"
    assert all(got is task for got, _, _ in results)
    heads = {id(head) for _, head, _ in results}
    assert heads == {id(task.head)}, "every thread must get the same head object"
    assert all(head is not None for _, head, _ in results), "no thread may see an unloaded head"
    assert all(loaded for _, _, loaded in results), "no thread may see a head with unloaded weights"


def test_concurrent_load_task_first_load_fails_waiters_retry_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first loader raises; waiters re-check under the lock, one reloads, and nobody sees a partial head."""
    registry = new_registry()
    task = registry.register_task(make_task())
    save_head(task, adapter_dir(task.name))

    class FlakyLoadError(Exception):
        pass

    real_load = torch.load
    load_calls: list[int] = []
    calls_lock = threading.Lock()

    def flaky_load(*args: Any, **kwargs: Any) -> Any:
        with calls_lock:
            load_calls.append(threading.get_ident())
            first = len(load_calls) == 1
        time.sleep(0.1)
        if first:
            raise FlakyLoadError("first load fails")
        return real_load(*args, **kwargs)

    monkeypatch.setattr(task_module.torch, "load", flaky_load)

    n_threads = 8
    barrier = threading.Barrier(n_threads)
    successes: list[tuple[nn.Module | None, bool]] = []
    failures: list[BaseException] = []
    results_lock = threading.Lock()

    def worker() -> None:
        barrier.wait(timeout=5)
        try:
            got = registry.load_task(task.name)
        except BaseException as exc:
            with results_lock:
                failures.append(exc)
            return
        head = got.head
        loaded = has_saved_weights(head)
        with results_lock:
            successes.append((head, loaded))

    threads = [threading.Thread(target=worker) for _ in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not any(t.is_alive() for t in threads), "load_task threads hung after a failed load"
    assert len(failures) + len(successes) == n_threads
    assert len(failures) == 1, f"only the first caller should see the error, got {failures!r}"
    assert isinstance(failures[0], FlakyLoadError)
    assert len(successes) == n_threads - 1
    assert all(head is not None and loaded for head, loaded in successes), "no thread may see a partial head"
    assert {id(head) for head, _ in successes} == {id(task.head)}, "waiters must share the one reloaded head"
    assert len(load_calls) == 2, f"expected the failed load plus exactly one retry, got {len(load_calls)}"
    assert has_saved_weights(task.head)


def test_load_task_twice_loads_once(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = new_registry()
    task = registry.register_task(make_task())
    save_head(task, adapter_dir(task.name))

    real_load = torch.load
    calls: list[int] = []

    def counting_load(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return real_load(*args, **kwargs)

    monkeypatch.setattr(task_module.torch, "load", counting_load)

    first = registry.load_task(task.name)
    head = first.head
    second = registry.load_task(task.name)

    assert len(calls) == 1
    assert second.head is head
    assert has_saved_weights(head)


def test_unload_then_load_task_reloads() -> None:
    registry = new_registry()
    task = registry.register_task(make_task())
    save_head(task, adapter_dir(task.name))

    registry.load_task(task.name)
    registry.unload_task(task.name)
    assert task.head is None

    registry.load_task(task.name)
    assert has_saved_weights(task.head)


# ---------------------------------------------------------------------------------------------------------------
# AC4: heads move to the inference device once, at load time, not in forward
# ---------------------------------------------------------------------------------------------------------------


def _device_of(call: tuple[Any, ...]) -> str:
    return str(call[0]) if call else ""


def test_load_model_head_accepts_device_and_moves_head_once(tmp_path: Path) -> None:
    assert "device" in inspect.signature(Task.load_model_head).parameters, "load_model_head must accept a device"
    task = make_task()
    save_head(task, tmp_path)

    head = task.load_model_head(tmp_path, device="cpu")

    assert isinstance(head, FakeHead)
    assert [_device_of(c) for c in head.to_calls] == ["cpu"]
    assert has_saved_weights(head)
    assert head.training is False


def test_registry_load_task_moves_head_to_inference_device_once() -> None:
    registry = new_registry()
    task = registry.register_task(make_task())
    save_head(task, adapter_dir(task.name))

    registry.load_task(task.name)
    registry.load_task(task.name)

    assert isinstance(task.head, FakeHead)
    assert [_device_of(c) for c in task.head.to_calls] == [config.tagger_inference_device]


def test_registry_load_task_uses_configured_inference_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """The device comes from config.tagger_inference_device, not a hardcoded "cpu"."""
    monkeypatch.setattr(config, "tagger_inference_device", "meta")
    registry = new_registry()
    task = registry.register_task(make_task())
    save_head(task, adapter_dir(task.name))

    registry.load_task(task.name)
    registry.load_task(task.name)

    assert isinstance(task.head, FakeHead)
    assert [_device_of(c) for c in task.head.to_calls] == ["meta"]
    assert all(p.device.type == "meta" for p in task.head.parameters())


def _transformer_with(task: Task) -> MultiTaskTransformer:
    """Build a MultiTaskTransformer without the singleton or the adapters-dir scan."""
    model = MultiTaskTransformer.__new__(MultiTaskTransformer)
    nn.Module.__init__(model)
    registry = new_registry()
    registry.register_task(task)
    model.registry = registry
    model.device = "cpu"
    model.pad_label = "O"
    return model


def _embedding(n_sentences: int = 3, n_tokens: int = 5) -> EmbeddingResult:
    rng = np.random.default_rng(0)
    return EmbeddingResult(
        word_embeddings=[rng.standard_normal((n_tokens, HIDDEN)).astype(np.float32) for _ in range(n_sentences)],
        sentence_embeddings=[rng.standard_normal(HIDDEN).astype(np.float32) for _ in range(n_sentences)],
        token_embeddings=[rng.standard_normal((n_tokens, HIDDEN)).astype(np.float32) for _ in range(n_sentences)],
        mapping=[
            SentenceTokenMapping(token_count=n_tokens, word_ids=[None, *range(n_tokens - 2), None])
            for _ in range(n_sentences)
        ],
    )


@pytest.mark.parametrize("task_type", [TaskType.SENTENCE, TaskType.TOKEN])
def test_forward_does_not_move_heads_to_device(task_type: TaskType, tmp_path: Path) -> None:
    task = make_task("t", task_type)
    save_head(task, tmp_path)
    task.load_model_head(tmp_path)
    assert isinstance(task.head, FakeHead)
    task.head.to_calls.clear()
    model = _transformer_with(task)

    outputs = model(_embedding())
    model(_embedding())

    assert "t" in outputs
    assert len(outputs["t"].labels) == 3
    assert task.head.to_calls == [], "forward must not move heads to the device on every call"


@pytest.mark.parametrize("task_type", [TaskType.SENTENCE, TaskType.TOKEN])
def test_forward_does_not_call_eval_on_heads(task_type: TaskType, tmp_path: Path) -> None:
    task = make_task("t", task_type)
    save_head(task, tmp_path)
    task.load_model_head(tmp_path)
    assert isinstance(task.head, FakeHead)
    task.head.eval_calls = 0
    model = _transformer_with(task)

    model(_embedding())

    assert task.head.eval_calls == 0, "heads are put in eval mode at load time, not in forward"


class _UnloadOnFirstHeadRead:
    """Stands in for the task returned by ``load_task``; unloads the task right after ``head`` is first read.

    This simulates another thread calling ``registry.unload_task`` after ``forward`` obtained the head but
    before it called it.
    """

    def __init__(self, task: Task, registry: TaskRegistry) -> None:
        self._task = task
        self._registry = registry
        self.head_reads = 0

    @property
    def head(self) -> nn.Module | None:
        self.head_reads += 1
        head = self._task.head
        if self.head_reads == 1:
            self._registry.unload_task(self._task.name)
        return head

    def __getattr__(self, name: str) -> Any:
        return getattr(self._task, name)


@pytest.mark.parametrize("task_type", [TaskType.SENTENCE, TaskType.TOKEN])
def test_forward_uses_obtained_head_when_task_is_unloaded_concurrently(
    task_type: TaskType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    task = make_task("t", task_type)
    save_head(task, tmp_path)
    task.load_model_head(tmp_path)
    model = _transformer_with(task)
    registry = model.registry
    real_load_task = registry.load_task

    def racing_load_task(task_name: str) -> Any:
        return _UnloadOnFirstHeadRead(real_load_task(task_name), registry)

    monkeypatch.setattr(registry, "load_task", racing_load_task)

    outputs = model(_embedding())

    assert task.head is None, "the concurrent unload should have run"
    assert "t" in outputs, "forward must use the head it obtained even if the task is unloaded meanwhile"
    assert len(outputs["t"].labels) == 3


# ---------------------------------------------------------------------------------------------------------------
# AC5: torch.load passes weights_only=True
# ---------------------------------------------------------------------------------------------------------------


def _torch_load_calls(source_file: Path) -> list[ast.Call]:
    tree = ast.parse(source_file.read_text(encoding="utf-8"))
    calls = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "load":
            if isinstance(func.value, ast.Name) and func.value.id == "torch":
                calls.append(node)
    return calls


@pytest.mark.parametrize(
    "relative",
    ["pipeline/heavy_tagger/task.py", "embedding.py"],
)
def test_torch_load_calls_pass_weights_only_true(relative: str) -> None:
    source_file = NLP_SRC / relative
    assert source_file.exists(), source_file
    calls = _torch_load_calls(source_file)
    assert calls, f"expected a torch.load call in {relative}"
    for call in calls:
        kw = {k.arg: k.value for k in call.keywords}
        assert "weights_only" in kw, f"torch.load at {relative}:{call.lineno} must pass weights_only=True"
        value = kw["weights_only"]
        assert isinstance(value, ast.Constant) and value.value is True, (
            f"torch.load at {relative}:{call.lineno} must pass weights_only=True"
        )


def test_load_model_head_calls_torch_load_with_weights_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    task = make_task()
    save_head(task, tmp_path)
    real_load = torch.load
    seen: list[dict[str, Any]] = []

    def spy_load(*args: Any, **kwargs: Any) -> Any:
        seen.append(dict(kwargs))
        return real_load(*args, **kwargs)

    monkeypatch.setattr(task_module.torch, "load", spy_load)

    task.load_model_head(tmp_path)

    assert len(seen) == 1
    assert seen[0].get("weights_only") is True
    assert seen[0].get("map_location") == "cpu"
