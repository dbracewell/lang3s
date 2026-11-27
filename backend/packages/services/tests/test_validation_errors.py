"""Story 026-generic-client-errors, criteria 5 and 6: the ``RequestValidationError`` handler returns ``detail`` as a
plain string, not a JSON-encoded string inside a string.

A small app registers the real ``validation_exception_handler`` from ``lang3s.services.apps.main`` and exposes routes
with a typed query parameter and a typed body, so FastAPI raises ``RequestValidationError`` on bad input.
"""

import json

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import BaseModel

from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import validation_exception_handler


class _Item(BaseModel):
    name: str
    count: int


def _client() -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]

    @app.get("/numbers")
    async def numbers(n: int) -> dict[str, int]:  # pyright: ignore[reportUnusedFunction]
        return {"n": n}

    @app.post("/items")
    async def items(item: _Item) -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        return {"name": item.name}

    return TestClient(app)


def _assert_plain_string(detail: object) -> str:
    assert isinstance(detail, str)
    assert not detail.startswith('"'), f"detail is JSON-encoded: {detail!r}"
    assert not detail.endswith('"'), f"detail is JSON-encoded: {detail!r}"
    assert "\\n" not in detail, f"detail contains an escaped newline: {detail!r}"
    try:
        decoded = json.loads(detail)
    except ValueError:
        decoded = None
    assert not isinstance(decoded, str), f"detail decodes to another string: {detail!r}"
    return detail


def test_invalid_query_param_detail_is_a_plain_string() -> None:
    response = _client().get("/numbers", params={"n": "not-a-number"})

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == 422
    assert body["reason"] == "validation_error"
    detail = _assert_plain_string(body["detail"])
    assert detail.startswith("query.n: ")
    assert detail == "query.n: Input should be a valid integer, unable to parse string as an integer"


def test_missing_query_param_detail_is_a_plain_string() -> None:
    response = _client().get("/numbers")

    assert response.status_code == 422
    body = response.json()
    assert body["reason"] == "validation_error"
    assert _assert_plain_string(body["detail"]) == "query.n: Field required"


def test_several_errors_are_joined_by_real_newlines() -> None:
    response = _client().post("/items", json={"count": "many"})

    assert response.status_code == 422
    body = response.json()
    assert body["reason"] == "validation_error"
    detail = _assert_plain_string(body["detail"])
    lines = detail.split("\n")
    assert lines == [
        "body.name: Field required",
        "body.count: Input should be a valid integer, unable to parse string as an integer",
    ]


@pytest.mark.parametrize("payload", [{"name": "x", "count": 1.5}, {"name": 3, "count": 1}])
def test_body_validation_detail_is_never_double_encoded(payload: dict[str, object]) -> None:
    response = _client().post("/items", json=payload)

    assert response.status_code == 422
    body = response.json()
    assert body["reason"] == "validation_error"
    detail = _assert_plain_string(body["detail"])
    assert detail.startswith("body.")


def test_real_app_registers_the_validation_handler() -> None:
    """The production app, not just the small test app, uses ``validation_exception_handler``."""
    assert main_app.exception_handlers[RequestValidationError] is validation_exception_handler
