"""Story 011-db-cli-url-redaction, criterion 3: ``RedactTransportTokens`` also hides passwords in Postgres URLs.

``RedactTransportTokens.redact`` and ``.filter`` replace the password in any ``postgresql://`` or
``postgresql+driver://`` URL, in a log message or its arguments, with ``[redacted]``. The user, host, port and database
stay. URLs without a password and messages without a URL are left unchanged, and the existing ``token=`` redaction
still works.
"""

import logging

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
