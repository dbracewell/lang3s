"""Runs the real annotation service (``annotation.main``) on stand-ins, so that a test can kill it with a signal.

The stand-ins are installed when this file is imported, not under ``__main__``: children import it again where
multiprocessing spawns them (macOS), and inherit it where it forks them (Linux).

The test passes a directory in ``STAND_IN_DIR`` and the port of its fake Redis in ``STAND_IN_REDIS_PORT``. In the
directory, the service appends each of its process IDs to ``pids`` and each batch it begins and ends to ``batches``.
While the file ``hold`` exists, batches with a document that it lists do not finish.
"""

import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import redis
import redis.asyncio as async_redis
from annotation_standins import StandInDatabase, annotated_document, install_service_stand_ins
from redis_standin import patch_redis_pools, pool_per_loop

from lang3s.core.schema import File
from lang3s.nlp.schema import Document
from lang3s.services.apps import annotation

DIRECTORY = Path(os.environ["STAND_IN_DIR"])
REDIS: dict[str, Any] = {"host": "127.0.0.1", "port": int(os.environ["STAND_IN_REDIS_PORT"])}


def _append(name: str, line: str) -> None:
    with (DIRECTORY / name).open("a", encoding="utf-8") as log:
        log.write(f"{line}\n")


def _log_process() -> None:
    _append("pids", str(os.getpid()))


def _is_held(doc_ids: list[str]) -> bool:
    try:
        return not set((DIRECTORY / "hold").read_text(encoding="utf-8").split()).isdisjoint(doc_ids)
    except FileNotFoundError:
        return False


def _pipeline(files: list[File], **_kwargs: Any) -> Iterator[list[Document]]:
    doc_ids = [str(file.doc_id) for file in files]
    _append("batches", f"begin {' '.join(doc_ids)}")
    while _is_held(doc_ids):
        time.sleep(0.02)
    _append("batches", f"end {' '.join(doc_ids)}")
    yield [annotated_document(doc_id) for doc_id in doc_ids]


def _do_nothing(*_args: Any, **_kwargs: Any) -> None:
    return None


patch_redis_pools(setattr, redis.ConnectionPool(**REDIS), pool_per_loop(lambda: async_redis.ConnectionPool(**REDIS)))
install_service_stand_ins(setattr, StandInDatabase(DIRECTORY / "database.sqlite"), DIRECTORY / "kb")
setattr(annotation, "build_pipeline", lambda **_kwargs: _pipeline)
for _name in ("register_ontology_provider", "get_ontology", "ontology_listener"):
    setattr(annotation, _name, _do_nothing)
_log_process()
os.register_at_fork(after_in_child=_log_process)

if __name__ == "__main__":
    annotation.main()
