/**
 * True when `error` is an `ErrorDetail`-like object whose `code` is exactly `code`.
 *
 * The generated client throws whatever the server sent (an object for JSON bodies, a string for text bodies, or a
 * `TypeError` for network failures), so this check must never throw.
 */
function hasErrorCode(error: unknown, code: number): boolean {
	return (
		typeof error === "object" &&
		error !== null &&
		(error as { code?: unknown }).code === code
	);
}

/**
 * True when `error` is an `ErrorDetail`-like object with a 409 (Conflict) code.
 *
 * Never throws, whatever the generated client rejected with.
 */
export function isConflictError(error: unknown): boolean {
	return hasErrorCode(error, 409);
}

/**
 * True when `error` is an `ErrorDetail`-like object with a 404 (Not Found) code.
 *
 * Never throws, whatever the generated client rejected with.
 */
export function isNotFoundError(error: unknown): boolean {
	return hasErrorCode(error, 404);
}

/**
 * True when `error` is an `ErrorDetail`-like object with a 400 (Bad Request) code.
 *
 * Never throws, whatever the generated client rejected with.
 */
export function isBadRequestError(error: unknown): boolean {
	return hasErrorCode(error, 400);
}

/**
 * True when `error` is an `ErrorDetail`-like object with a 413 (Payload Too Large) code.
 *
 * Never throws, whatever the generated client rejected with.
 */
export function isPayloadTooLargeError(error: unknown): boolean {
	return hasErrorCode(error, 413);
}

/**
 * True when `error` is an `ErrorDetail`-like object with a 429 (Too Many Requests) code.
 *
 * Never throws, whatever the generated client rejected with.
 */
export function isTooManyRequestsError(error: unknown): boolean {
	return hasErrorCode(error, 429);
}
