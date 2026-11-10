# Lang3s Core (`lang3s-core`)

Foundational infrastructure, concurrency engines, file ingestion pipelines, and common utilities for the Lang3s ecosystem.

---

## Overview

`lang3s-core` serves as the foundational shared kernel for Lang3s. It provides shared services used across all high-level language, pipeline, and modeling packages:

- **Runtime Configuration**: Environment-driven settings with Pydantic V2 and Docker secret mounting (`config.py`).
- **Resilient Logging & Security**: Redaction of sensitive URL tokens, structured logging, and third-party log noise suppression (`logger.py`).
- **Domain Exceptions**: HTTP status-coded exception hierarchy for direct REST API mapping (`exceptions.py`).
- **Normalizers**: Text cleaning (HTML entities, zero-width characters, smart quotes, NFC Unicode) and URL canonicalization (`normalizers.py`).
- **Retries**: Configurable exponential backoff decorators for synchronous and asynchronous functions with exception exclusion (`retries.py`).
- **Redis Client**: Synchronous and asynchronous Redis wrappers with auto-reconnecting connection pools, JSON serialization, and Pydantic validation (`redis.py`).
- **Parallelism & Concurrency**:
  - `ThreadingManager`: Barrier-synchronized multi-threaded stream pipelines.
  - `MultiprocessingManager`: Process pool manager bypassing the GIL across spawn/fork contexts.
  - `AsyncManager`: Asynchronous stream mapper coordinating asyncio tasks with signal handling.
  - `TaskRunner`: Sequential, threaded, and multiprocess batch executors.
- **File I/O & Parsers**:
  - Unified reader interfaces (`FileReader`, `StructuredFileReader`, `FileFormat`).
  - Parsers for Plain Text, Markdown, HTML, JSON, JSON Lines, and CSV/TSV.
  - Automatic MIME type sniffing and decoding with Latin-1 fallbacks.

---

## Architecture & Module Organization

```
packages/core/src/lang3s/core/
├── __init__.py           # Exports config, DEFAULT_LOGGER, get_logger
├── config.py             # Runtime settings, secret loading, device assignments
├── constants.py          # Color schemes and visualization palettes
├── exceptions.py         # HTTP-coded domain exception hierarchy
├── logger.py             # Redacting log filters, Uvicorn-style formatting
├── normalizers.py        # Text & URL normalization pipelines
├── redis.py              # Sync/Async Redis clients and connection pools
├── retries.py            # @retry and @retry_async backoff decorators
│
├── extra/                # Core algorithms and execution helpers
│   ├── asyncio.py        # BackgroundAsyncRunner and run_sync
│   ├── collections.py    # Binary search and deterministic hashed selection
│   ├── itertools.py      # None-filtering and batching generators
│   └── typing.py         # ShutdownEvent protocol and SingletonMeta
│
├── io/                   # Ingestion, format parsing, and file readers
│   ├── decoders.py       # Base64 and text character decoding
│   ├── jsonlines.py      # Streaming JSONL reader and writer
│   ├── mime_type.py      # Extension and magic-byte MIME type detection
│   └── format/
│       ├── __init__.py   # FileFormat enum and reader factory
│       ├── core.py       # FileReader, StructuredFileReader, FileParameters
│       ├── csvr.py       # CSV and TSV reader
│       ├── filer.py      # Native Lang3s File schema reader
│       ├── jsonr.py      # Arbitrary JSON and JSON Lines reader
│       ├── text.py       # Text, Markdown, and HTML reader
│       └── parser/
│           ├── __init__.py              # Unified parse() dispatcher
│           ├── typedefs.py              # ParseResult and Parser protocol
│           └── text/
│               ├── html_parser.py       # BeautifulSoup HTML parser
│               ├── markdown_parser.py   # Python-Markdown parser
│               └── plain_text_parser.py # Plain text normalizer
│
├── parallel/             # Concurrency and distributed streaming
│   ├── __init__.py       # Manager and queue exports
│   ├── core.py           # Event models, QueueSource, and RedisQueueSource
│   ├── asyncm.py         # AsyncManager and AsyncQueueSource
│   ├── process.py        # MultiprocessingManager and MultiprocessingQueueSource
│   ├── task_runner.py    # Threaded and multiprocessing batch runners
│   └── thread.py         # ThreadingManager and BasicQueueSource
│
└── schema/               # Core data models
    └── __init__.py       # File and FileKind models
```

---

## Key Components

### 1. Concurrency & Parallelism (`parallel/`)

Lang3s provides uniform interfaces for stream processing across threads, processes, and async tasks:

```python
from lang3s.core.parallel import ThreadingManager, Event

manager = ThreadingManager(workers=4)
queue = manager.create_queue()

# Put items into the queue
queue.put(Event(payload="sample task"))
queue.stop()  # Broadcast StopEvent to all workers

def process_event(event):
    return Event(payload=event.payload.upper())

# Stream mapped results in parallel
for result in manager.imap(process_event, queue):
    print(result.payload)
```

### 2. File Format Ingestion (`io/format/`)

Read single files or entire directories uniformly using the `FileFormat` enum:

```python
from pathlib import Path
from lang3s.core.io.format import FileFormat
from lang3s.core.io.format.core import FileParameters

# Ingest CSV files
csv_reader = FileFormat.CSV.reader()
params = FileParameters(content="text_column", title="headline")
files = list(csv_reader(Path("data/docs.csv"), params))

# Ingest Markdown or HTML with automatic metadata extraction
md_reader = FileFormat.MARKDOWN.reader()
files = list(md_reader(Path("docs/README.md")))
```

### 3. Retries & Resilience (`retries.py`)

```python
from lang3s.core.retries import retry, retry_async

@retry(max_retries=3, delay_base=2, no_retry=(ValueError, KeyError))
def fetch_data():
    ...

@retry_async(max_retries=5)
async def query_api():
    ...
```

---

## Running Tests

Run test suites using `uv`:

```bash
uv run pytest packages/core
```
