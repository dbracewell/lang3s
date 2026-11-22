"""Story 011-db-cli-url-redaction, criterion 3: ``RedactTransportTokens`` also hides passwords in Postgres URLs.

``RedactTransportTokens.redact`` and ``.filter`` replace the password in any ``postgresql://`` or
``postgresql+driver://`` URL, in a log message or its arguments, with ``[redacted]``. The user, host, port and database
stay. URLs without a password and messages without a URL are left unchanged, and the existing ``token=`` redaction
still works.
"""

import io
import logging
import sys
from typing import Any

import pytest

from lang3s.core.logger import RedactTransportTokens

PASSWORD = "pw-S3cret"


def _record(msg: object, args: object = None) -> logging.LogRecord:
    return logging.LogRecord("lang3s.test", logging.ERROR, __file__, 1, msg, args, None)  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            f"postgresql://user:{PASSWORD}@host:5432/db",
            "postgresql://user:[redacted]@host:5432/db",
        ),
        (
            f"postgresql+psycopg://user:{PASSWORD}@host:5432/db",
            "postgresql+psycopg://user:[redacted]@host:5432/db",
        ),
        (
            f"postgresql+asyncpg://lang3s:{PASSWORD}@db.internal/lang3s",
            "postgresql+asyncpg://lang3s:[redacted]@db.internal/lang3s",
        ),
    ],
    ids=["postgresql", "postgresql+psycopg", "postgresql+asyncpg"],
)
def test_011_c3_redact_replaces_the_password_in_a_postgres_url(url: str, expected: str):
    """criterion 3: the password becomes [redacted]; scheme, user, host, port and database stay."""
    assert RedactTransportTokens.redact(url) == expected


def test_011_c3_redact_replaces_the_password_in_a_url_inside_a_sentence():
    """criterion 3: a URL embedded in surrounding text (as in a driver error) is redacted in place."""
    message = f"connection to postgresql+psycopg://admin:{PASSWORD}@db.example:6543/app failed: timeout"
    assert RedactTransportTokens.redact(message) == (
        "connection to postgresql+psycopg://admin:[redacted]@db.example:6543/app failed: timeout"
    )


def test_011_c3_redact_replaces_every_password_in_a_message():
    """criterion 3: every Postgres URL in a message has its password redacted, not just the first one."""
    message = f"from postgresql://a:{PASSWORD}@h1/d1 to postgresql+asyncpg://b:other-secret@h2/d2"
    redacted = RedactTransportTokens.redact(message)
    assert redacted == "from postgresql://a:[redacted]@h1/d1 to postgresql+asyncpg://b:[redacted]@h2/d2"


def test_011_c3_redact_handles_a_percent_encoded_password():
    """criterion 3: a percent-encoded password (``%40`` for ``@``, ``%3A`` for ``:``) is fully redacted."""
    redacted = RedactTransportTokens.redact("postgresql://user:p%3Ass%40word@host:5432/db")
    assert redacted == "postgresql://user:[redacted]@host:5432/db"


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://user@host:5432/db",
        "postgresql+psycopg://host/db",
        "postgresql:///db",
    ],
    ids=["user-only", "host-only", "socket"],
)
def test_011_c3_redact_leaves_a_postgres_url_without_a_password_unchanged(url: str):
    """criterion 3: a URL with no password has nothing to redact and stays as it is."""
    assert RedactTransportTokens.redact(url) == url
    assert RedactTransportTokens.redact(f"connecting to {url} now") == f"connecting to {url} now"


@pytest.mark.parametrize(
    "message",
    ["Database schema is up to date", "user:pass@host is not a URL", "https://user:pw@example.com/x", ""],
    ids=["plain", "no-scheme", "other-scheme", "empty"],
)
def test_011_c3_redact_leaves_a_message_without_a_postgres_url_unchanged(message: str):
    """criterion 3: a message with no postgresql URL is left unchanged."""
    assert RedactTransportTokens.redact(message) == message


def test_011_c3_redact_still_redacts_query_tokens():
    """criterion 3: the existing token= and access_token= redaction keeps working alongside URL redaction."""
    assert RedactTransportTokens.redact("GET /ws?token=abc123&x=1") == "GET /ws?token=[redacted]&x=1"
    assert RedactTransportTokens.redact("GET /ws?a=1&access_token=xyz") == "GET /ws?a=1&access_token=[redacted]"
    combined = RedactTransportTokens.redact(f"GET /ws?token=abc postgresql://u:{PASSWORD}@h/d")
    assert combined == "GET /ws?token=[redacted] postgresql://u:[redacted]@h/d"


def test_011_c3_redact_returns_non_strings_unchanged():
    """criterion 3: non-string values pass through untouched."""
    sentinel = object()
    assert RedactTransportTokens.redact(sentinel) is sentinel
    assert RedactTransportTokens.redact(5432) == 5432


def test_011_c3_filter_redacts_the_url_in_the_message():
    """criterion 3: filter() redacts a Postgres URL password in record.msg and keeps the record."""
    record = _record(f"cannot reach postgresql://user:{PASSWORD}@host:5432/db")
    assert RedactTransportTokens().filter(record) is True
    assert PASSWORD not in record.getMessage()
    assert record.getMessage() == "cannot reach postgresql://user:[redacted]@host:5432/db"


def test_011_c3_filter_redacts_the_url_in_tuple_args():
    """criterion 3: filter() redacts a Postgres URL password passed as a positional argument."""
    record = _record("cannot reach %s (attempt %d)", (f"postgresql+psycopg://user:{PASSWORD}@host/db", 3))
    assert RedactTransportTokens().filter(record) is True
    assert isinstance(record.args, tuple)
    assert record.args == ("postgresql+psycopg://user:[redacted]@host/db", 3)
    assert record.getMessage() == "cannot reach postgresql+psycopg://user:[redacted]@host/db (attempt 3)"


def test_011_c3_filter_redacts_the_url_in_dict_args():
    """criterion 3: filter() redacts a Postgres URL password passed as a mapping argument."""
    record = _record("cannot reach %(url)s", ({"url": f"postgresql+asyncpg://user:{PASSWORD}@host/db"},))
    assert RedactTransportTokens().filter(record) is True
    assert record.args == {"url": "postgresql+asyncpg://user:[redacted]@host/db"}
    assert record.getMessage() == "cannot reach postgresql+asyncpg://user:[redacted]@host/db"


def test_011_c3_filter_leaves_records_without_a_url_unchanged():
    """criterion 3: a record with no Postgres URL keeps its message and arguments."""
    record = _record("loaded %d nodes from %s", (4, "postgresql://user@host/db"))
    assert RedactTransportTokens().filter(record) is True
    assert record.msg == "loaded %d nodes from %s"
    assert record.args == (4, "postgresql://user@host/db")


# Review round: edge cases of Postgres URL redaction -------------------------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        "postgresql://host:5432/db?user=admin@example.com",
        "postgresql://host:5432/db#section@1",
        '{"url":"postgresql://host:5432/db","email":"a@b.com"}',
    ],
    ids=["query-email", "fragment-at", "json-email"],
)
def test_011_c3_redact_leaves_a_passwordless_url_with_a_port_and_a_later_at_unchanged(message: str):
    """criterion 3: ``host:port`` followed later by an ``@`` (query, fragment, other text) is not a password."""
    assert RedactTransportTokens.redact(message) == message


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql://user:p@ss@host:5432/db", "postgresql://user:[redacted]@host:5432/db"),
        ("postgresql://user:p:ss@host:5432/db", "postgresql://user:[redacted]@host:5432/db"),
    ],
    ids=["unencoded-at", "unencoded-colon"],
)
def test_011_c3_redact_fully_redacts_a_password_with_unencoded_reserved_characters(url: str, expected: str):
    """criterion 3: an unencoded ``@`` or ``:`` inside the password does not leave part of it behind."""
    assert RedactTransportTokens.redact(url) == expected


def test_011_c3_redact_replaces_the_password_when_the_username_is_empty():
    """criterion 3: ``postgresql://:secret@host`` still has its password redacted."""
    assert RedactTransportTokens.redact("postgresql://:secret@host/db") == "postgresql://:[redacted]@host/db"


def test_011_c3_redact_leaves_an_empty_password_unchanged():
    """criterion 3: ``user:@host`` has no password to redact, so it stays as it is."""
    assert RedactTransportTokens.redact("postgresql://user:@host/db") == "postgresql://user:@host/db"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("POSTGRESQL://user:secret@host/db", "POSTGRESQL://user:[redacted]@host/db"),
        ("postgresql://user:secret@[::1]:5432/db", "postgresql://user:[redacted]@[::1]:5432/db"),
    ],
    ids=["uppercase-scheme", "ipv6-host"],
)
def test_011_c3_redact_handles_an_uppercase_scheme_and_an_ipv6_host(url: str, expected: str):
    """criterion 3: the scheme matches case-insensitively and a bracketed IPv6 host is kept intact."""
    assert RedactTransportTokens.redact(url) == expected


def test_011_c3_redact_replaces_both_passwords_in_comma_separated_urls():
    """criterion 3: two URLs joined by a comma each have their password redacted."""
    redacted = RedactTransportTokens.redact("postgresql://u1:p1@h1/d1,postgresql://u2:p2@h2/d2")
    assert redacted == "postgresql://u1:[redacted]@h1/d1,postgresql://u2:[redacted]@h2/d2"


# Review round: filter() with exception objects -------------------------------------------------------------------

EXC_URL = f"postgresql+psycopg://user:{PASSWORD}@host:5432/db"


def _exception() -> Exception:
    return RuntimeError(f"connection to {EXC_URL} failed")


def test_011_c3_filter_redacts_an_exception_passed_in_tuple_args():
    """criterion 3: an exception argument whose str() holds a Postgres URL is redacted before formatting."""
    record = _record("push failed: %s", (_exception(),))
    assert RedactTransportTokens().filter(record) is True
    message = record.getMessage()
    assert PASSWORD not in message
    assert "[redacted]" in message


def test_011_c3_filter_redacts_an_exception_passed_in_dict_args():
    """criterion 3: an exception value in a mapping argument is redacted before formatting."""
    record = _record("push failed: %(error)s", ({"error": _exception()},))
    assert RedactTransportTokens().filter(record) is True
    message = record.getMessage()
    assert PASSWORD not in message
    assert "[redacted]" in message


def test_011_c3_filter_redacts_an_exception_passed_as_the_message():
    """criterion 3: an exception used directly as record.msg is redacted."""
    record = _record(_exception())
    assert RedactTransportTokens().filter(record) is True
    message = record.getMessage()
    assert PASSWORD not in message
    assert "[redacted]" in message


def test_011_c3_filter_keeps_non_string_non_exception_args_for_formatting():
    """criterion 3: ints and None pass through unchanged, so ``%d`` formatting still works."""
    record = _record("attempt %d of %s, url %s", (3, None, EXC_URL))
    assert RedactTransportTokens().filter(record) is True
    assert isinstance(record.args, tuple)
    assert record.args[0] == 3 and record.args[1] is None
    assert record.getMessage() == "attempt 3 of None, url postgresql+psycopg://user:[redacted]@host:5432/db"


# Story 013-db-cli-connection-failure-redaction, criterion 4: tracebacks are redacted too -------------------------

S013_URL = "postgresql://user:secret@host/db"


@pytest.fixture
def s013_logger(request: pytest.FixtureRequest):
    """A uniquely named, non-propagating logger whose one StreamHandler has a plain Formatter and the filter."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    handler.addFilter(RedactTransportTokens())
    logger = logging.getLogger(f"lang3s.test.s013.{request.node.name}")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        yield logger, stream
    finally:
        logger.removeHandler(handler)
        handler.close()


def _s013_assert_redacted_traceback(output: str) -> None:
    assert "Traceback" in output, f"traceback missing from handler output: {output!r}"
    assert "secret" not in output, f"handler output leaks the URL password: {output!r}"
    assert "[redacted]" in output, f"handler output has no redaction marker: {output!r}"
    assert "postgresql://user:[redacted]@host/db" in output, output


def test_013_c4_logger_exception_redacts_the_url_password_in_the_traceback(s013_logger: Any):
    """criterion 4: ``logger.exception`` on an error whose message holds a Postgres URL prints no password."""
    logger, stream = s013_logger
    try:
        raise RuntimeError(f"connection to {S013_URL} failed")
    except RuntimeError:
        logger.exception("push failed")
    _s013_assert_redacted_traceback(stream.getvalue())
    assert "push failed" in stream.getvalue()


def test_013_c4_exc_info_true_redacts_the_url_password_in_the_traceback(s013_logger: Any):
    """criterion 4: ``logger.error(..., exc_info=True)`` is redacted the same way."""
    logger, stream = s013_logger
    try:
        raise ValueError(f"bad url {S013_URL}")
    except ValueError:
        logger.error("push failed", exc_info=True)
    _s013_assert_redacted_traceback(stream.getvalue())


@pytest.mark.parametrize("form", ("instance", "sys.exc_info"))
def test_013_c4_explicit_exc_info_redacts_the_url_password_in_the_traceback(s013_logger: Any, form: str):
    """criterion 4: an explicit ``exc_info``, given as the exception instance or as a ``sys.exc_info()`` 3-tuple,
    is redacted too."""
    logger, stream = s013_logger
    try:
        raise RuntimeError(f"connection to {S013_URL} failed")
    except RuntimeError as error:
        exc_info = error if form == "instance" else sys.exc_info()
        if form == "sys.exc_info":
            assert isinstance(exc_info, tuple) and len(exc_info) == 3 and exc_info[1] is error
        logger.warning("push failed", exc_info=exc_info)
    _s013_assert_redacted_traceback(stream.getvalue())


def test_013_c4_chained_cause_with_a_url_is_redacted_in_the_traceback(s013_logger: Any):
    """criterion 4: a URL in a chained cause's message is redacted in the formatted traceback."""
    logger, stream = s013_logger
    try:
        try:
            raise ConnectionError(f"refused: {S013_URL}")
        except ConnectionError as cause:
            raise RuntimeError("could not connect") from cause
    except RuntimeError:
        logger.exception("push failed")
    output = stream.getvalue()
    _s013_assert_redacted_traceback(output)
    assert "could not connect" in output and "ConnectionError" in output, output


def test_013_c4_traceback_without_a_url_is_unchanged(s013_logger: Any):
    """criterion 4: a traceback with nothing to redact keeps its text."""
    logger, stream = s013_logger
    try:
        raise RuntimeError("plain failure")
    except RuntimeError:
        logger.exception("push failed")
    output = stream.getvalue()
    assert "Traceback" in output and "RuntimeError: plain failure" in output, output
    assert "[redacted]" not in output, output


def test_013_c4_stack_info_with_a_url_on_the_call_site_line_is_redacted(s013_logger: Any):
    """criterion 4: with ``stack_info=True`` the stack text quotes the call site's source line; a Postgres URL on that
    line is redacted in the handler output."""
    logger, stream = s013_logger
    logger.warning("connecting", stack_info=True, extra={"url": "postgresql://user:secret@host/db"})
    output = stream.getvalue()
    assert "Stack (most recent call last)" in output, output
    assert "postgresql://user:" in output, f"sanity: the stack text should quote the call-site line: {output!r}"
    assert "secret" not in output, f"stack info leaks the URL password: {output!r}"
    assert "[redacted]" in output, output


def test_013_c4_filter_redacts_a_url_in_a_stack_info_string():
    """criterion 4: a record whose ``stack_info`` string holds a Postgres URL is redacted by the filter."""
    record = _record("connecting")
    record.stack_info = f'Stack (most recent call last):\n  File "x.py", line 1, in <module>\n    connect("{S013_URL}")'
    assert RedactTransportTokens().filter(record) is True
    assert record.stack_info is not None
    assert "secret" not in record.stack_info, record.stack_info
    assert "postgresql://user:[redacted]@host/db" in record.stack_info, record.stack_info


def test_013_c4_filter_redacts_a_url_in_an_already_cached_exc_text():
    """criterion 4: a record whose ``exc_text`` was cached (with a URL) before the filter ran is still redacted, both
    on the record and in the formatted output."""
    record = logging.LogRecord("lang3s.test", logging.ERROR, __file__, 1, "push failed", None, None)
    record.exc_text = f"Traceback (most recent call last):\nRuntimeError: connection to {S013_URL} failed"
    assert RedactTransportTokens().filter(record) is True
    assert record.exc_text is not None
    assert "secret" not in record.exc_text, record.exc_text
    assert "postgresql://user:[redacted]@host/db" in record.exc_text, record.exc_text
    output = logging.Formatter("%(levelname)s %(message)s").format(record)
    assert "secret" not in output and "[redacted]" in output, output


@pytest.mark.parametrize(
    ("leaky_value", "expected"),
    (
        ("postgresql+psycopg://user:secret@host/db", "postgresql+psycopg://user:[redacted]@host/db"),
        ("https://api.example.com/v1?token=abc123", "https://api.example.com/v1?token=[redacted]"),
    ),
    ids=("driver-url", "query-token"),
)
def test_013_c4_traceback_with_a_driver_url_or_a_query_token_is_redacted(
    s013_logger: Any, leaky_value: str, expected: str
):
    """criterion 4: a ``postgresql+driver://`` URL password and a ``?token=`` value in a traceback are redacted."""
    logger, stream = s013_logger
    hidden = "secret" if "secret" in leaky_value else "abc123"
    try:
        raise RuntimeError(f"request to {leaky_value} failed")
    except RuntimeError:
        logger.exception("push failed")
    output = stream.getvalue()
    assert "Traceback" in output, output
    assert hidden not in output, f"handler output leaks {hidden!r}: {output!r}"
    assert expected in output, output
