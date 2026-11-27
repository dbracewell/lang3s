/**
 * In-memory sliding-window rate limiter. Each key keeps its hits in time order; a hit at time `t` counts while
 * `now - t < windowMs`. Keys are kept in the order they were last hit, so expired keys are pruned from the front
 * and, past `maxKeys`, the least recently hit key is evicted. State is per process.
 */
export type RateLimiter = {
	/** True when `key` has at least `max` hits in the current window. Does not count as a hit. */
	isLimited(key: string): boolean;
	/** Records a hit for `key`. */
	hit(key: string): void;
	/**
	 * Checks every key and, unless one is limited, records a hit on each, in one synchronous step. Returns
	 * `null` (recording nothing) when a key is limited, otherwise a `release` that removes exactly those hits.
	 * `release` is idempotent; an un-released hit ages out like any other.
	 */
	tryAcquire(keys: string[]): (() => void) | null;
	/** Forgets every key. */
	reset(): void;
	/** The number of keys currently tracked. */
	size(): number;
};

/** One recorded hit. Hits are removed by identity, so two hits with the same timestamp stay distinct. */
type Hit = { at: number };

/** The generic message for a request refused by a rate limit. */
export const RATE_LIMIT_MESSAGE = "Too many attempts, try again later";

export function createRateLimiter({
	max,
	windowMs,
	maxKeys = 10_000,
}: {
	max: number;
	windowMs: number;
	maxKeys?: number;
}): RateLimiter {
	const hits = new Map<string, Hit[]>();

	const recent = (key: string, now: number): Hit[] =>
		hits.get(key)?.filter((h) => now - h.at < windowMs) ?? [];

	const isLimited = (key: string): boolean =>
		recent(key, Date.now()).length >= max;

	const record = (key: string): Hit => {
		const now = Date.now();
		const hit: Hit = { at: now };
		const times = recent(key, now);
		times.push(hit);
		hits.delete(key);
		for (const [k, hs] of hits) {
			if (now - hs[hs.length - 1].at < windowMs) break;
			hits.delete(k);
		}
		hits.set(key, times);
		for (const k of hits.keys()) {
			if (hits.size <= maxKeys) break;
			hits.delete(k);
		}
		return hit;
	};

	const remove = (key: string, hit: Hit): void => {
		const rest = hits.get(key)?.filter((h) => h !== hit);
		if (rest?.length) hits.set(key, rest);
		else hits.delete(key);
	};

	return {
		isLimited,
		hit(key) {
			record(key);
		},
		tryAcquire(keys) {
			if (keys.some(isLimited)) return null;
			const acquired = keys.map((key) => [key, record(key)] as const);
			// Removing by identity makes a repeated release a no-op.
			return () => {
				for (const [key, hit] of acquired) remove(key, hit);
			};
		},
		reset() {
			hits.clear();
		},
		size() {
			return hits.size;
		},
	};
}

/** Failed sign-ins, keyed by `email:<normalized email>`. */
export const loginEmailLimiter = createRateLimiter({
	max: 5,
	windowMs: 60_000,
});

/** Failed sign-ins, keyed by `ip:<client ip>`. Separate from the email limiter so an email flood cannot evict it. */
export const loginIpLimiter = createRateLimiter({ max: 5, windowMs: 60_000 });

/** Wrong `/install` passphrases, keyed by `ip:<client ip>`. */
export const installLimiter = createRateLimiter({ max: 5, windowMs: 60_000 });

/** `/api/verify` requests, keyed by `ip:<client ip>`. */
export const verifyLimiter = createRateLimiter({ max: 100, windowMs: 60_000 });
