/** First reconnect delay, in milliseconds. */
export const INITIAL_RECONNECT_DELAY_MS = 2000;

/** Upper bound for any reconnect delay, in milliseconds. */
export const MAX_RECONNECT_DELAY_MS = 60_000;

/**
 * Reconnect delay for the given zero-based attempt: exponential from 2 seconds, capped at
 * 60 seconds, with "equal jitter" (half of the step is fixed, half is random).
 *
 * For huge attempts `2 ** attempt` overflows to `Infinity`, which the cap turns back into
 * 60 seconds, so the result always stays finite.
 */
export function reconnectDelay(
	attempt: number,
	random: () => number = Math.random,
): number {
	const step = Math.min(
		INITIAL_RECONNECT_DELAY_MS * 2 ** attempt,
		MAX_RECONNECT_DELAY_MS,
	);
	const half = step / 2;
	return half + random() * half;
}
