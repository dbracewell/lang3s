status: approved
approved_by: David Bracewell
approved_hash: a183030cbb69df78e699f1d74d326ef9a77ee4d33a8620a5b34ced8b583c64ca

# 052-generic-500-error-detail Unexpected server errors return a generic ErrorDetail
Depends on: none

## User story
As a Lang3s web app user, I want every unexpected backend error to come back as a JSON `ErrorDetail` with a generic message, so that the app can show a consistent error and no internal detail ever reaches the browser.

## Acceptance criteria
- [ ] When a route in `lang3s.services.apps.main` raises an exception that is not a `CodedException`, `HTTPException` or `RequestValidationError`, the response is 500 with a JSON `ErrorDetail` body: `code` 500, `reason` `internal_error`, and the `detail` "Internal server error".
- [ ] The response body contains no exception message, exception type name, traceback, or file path from the raised error.
- [ ] The exception and its traceback are logged on the server through `lang3s.core.get_logger`.
- [ ] Responses for `CodedException`, `HTTPException` and `RequestValidationError` are unchanged.
- [ ] The OpenAPI schema for `main.app` documents a 500 `ErrorDetail` response on every operation.
- [ ] A test covers a corrupt Parquet file under `annotations/job_id=1/` in `analytics_data_dir`. `GET /analytics/annotations/counts?group_by=type` returns the generic 500 `ErrorDetail`, and the body does not contain the file path.

## Out of scope
- Changing which exceptions existing repositories raise.
- Error handling in the annotation worker app (`apps/annotation.py`).
- Frontend error display.
