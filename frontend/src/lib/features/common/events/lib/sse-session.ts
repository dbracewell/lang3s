/**
 * How often `GET /api/stream` re-checks the caller's session while the stream is open.
 * The stream closes at the next check after the session ends, is revoked, or the user is banned.
 */
export const SESSION_RECHECK_MS = 30_000;
