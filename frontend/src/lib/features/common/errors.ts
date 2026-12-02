/**
 * True when `error` is an `ErrorDetail`-like object with a 409 (Conflict) code.
 *
 * The generated client throws whatever the server sent (an object for JSON bodies, a string for text bodies, or a
 * `TypeError` for network failures), so this check must never throw.
 */
export function isConflictError(error: unknown): boolean {
	return (
		typeof error === "object" &&
		error !== null &&
		(error as { code?: unknown }).code === 409
	);
}
