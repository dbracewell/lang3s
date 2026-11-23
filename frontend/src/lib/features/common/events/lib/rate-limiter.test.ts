import { afterEach, describe, expect, it, vi } from "vitest";
import {
	MAX_RATE_LIMIT_ENTRIES,
	checkRateLimit,
	clearRateLimitStore,
	clientIpKey,
	rateLimitEntryCount,
} from "./rate-limiter.ts";

afterEach(() => {
	clearRateLimitStore();
	vi.useRealTimers();
});

describe("SSE rate limiter", () => {
	it("normalizes forwarded addresses and rejects oversized keys", () => {
		expect(clientIpKey("203.0.113.4, proxy")).toBe("203.0.113.4");
		expect(clientIpKey("x".repeat(65))).toBe("unknown");
	});

	it("expires entries lazily without a process-global interval", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		expect(checkRateLimit("203.0.113.4")).toBe(true);
		expect(rateLimitEntryCount()).toBe(1);

		vi.setSystemTime(60_001);
		expect(rateLimitEntryCount()).toBe(0);
	});

	it("caps high-cardinality keys", () => {
		for (let index = 0; index < MAX_RATE_LIMIT_ENTRIES; index++) {
			expect(
				checkRateLimit(
					`203.0.${Math.floor(index / 256)}.${index % 256}`,
				),
			).toBe(true);
		}
		expect(checkRateLimit("198.51.100.1")).toBe(false);
		expect(rateLimitEntryCount()).toBe(MAX_RATE_LIMIT_ENTRIES);
	});
});

// Story 017-mutate-gate-edge-cases, criterion 2: `pnpm run mutate` on a branch that changes rate-limiter.ts
// exits 0. These pin the limiter's existing behavior at its boundaries so Stryker's mutants are killed.
const MAX_REQUESTS = 50;
const WINDOW_MS = 60_000;

/** Fills the store to MAX_RATE_LIMIT_ENTRIES distinct keys, starting at key number ``from``. */
function fillStore(from = 0, count = MAX_RATE_LIMIT_ENTRIES): void {
	for (let index = from; index < from + count; index++) {
		expect(checkRateLimit(`key-${index}`)).toBe(true);
	}
}

describe("clientIpKey (story 017, criterion 2)", () => {
	it("criterion 2: trims whitespace around the first forwarded address", () => {
		expect(clientIpKey("  203.0.113.4  , proxy")).toBe("203.0.113.4");
		expect(clientIpKey("\t198.51.100.7\t")).toBe("198.51.100.7");
	});

	it("criterion 2: a missing header is unknown", () => {
		expect(clientIpKey(null)).toBe("unknown");
	});

	it.each(["", "   ", ",", " , 203.0.113.4"])(
		"criterion 2: a blank first address (%j) is unknown",
		(header) => {
			expect(clientIpKey(header)).toBe("unknown");
		},
	);

	it("criterion 2: a 64-character address is kept and a 65-character one is not", () => {
		const sixtyFour = "a".repeat(64);
		expect(clientIpKey(sixtyFour)).toBe(sixtyFour);
		expect(clientIpKey(`${sixtyFour}, proxy`)).toBe(sixtyFour);
		expect(clientIpKey("a".repeat(65))).toBe("unknown");
	});

	it("criterion 2: the length limit applies after trimming", () => {
		const sixtyFour = "b".repeat(64);
		expect(clientIpKey(`  ${sixtyFour}  `)).toBe(sixtyFour);
	});
});

describe("checkRateLimit request limit (story 017, criterion 2)", () => {
	it("criterion 2: allows exactly 50 requests per key in a window and rejects the 51st", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		for (let request = 1; request <= MAX_REQUESTS; request++) {
			expect(checkRateLimit("203.0.113.4"), `request ${request}`).toBe(
				true,
			);
		}
		expect(checkRateLimit("203.0.113.4")).toBe(false);
		expect(checkRateLimit("203.0.113.4")).toBe(false);
	});

	it("criterion 2: counts each key separately", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		for (let request = 0; request < MAX_REQUESTS; request++) {
			checkRateLimit("203.0.113.4");
		}
		expect(checkRateLimit("203.0.113.4")).toBe(false);
		expect(checkRateLimit("198.51.100.1")).toBe(true);
	});

	it("criterion 2: a request at exactly resetAt still counts against the current window", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		for (let request = 0; request < MAX_REQUESTS; request++) {
			expect(checkRateLimit("203.0.113.4")).toBe(true);
		}
		vi.setSystemTime(WINDOW_MS);
		expect(checkRateLimit("203.0.113.4")).toBe(false);
	});

	it("criterion 2: the window resets one millisecond after resetAt", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		for (let request = 0; request <= MAX_REQUESTS; request++) {
			checkRateLimit("203.0.113.4");
		}
		expect(checkRateLimit("203.0.113.4")).toBe(false);

		vi.setSystemTime(WINDOW_MS + 1);
		// A fresh window: 50 more requests are allowed, then the 51st is rejected again.
		for (let request = 1; request <= MAX_REQUESTS; request++) {
			expect(checkRateLimit("203.0.113.4"), `request ${request}`).toBe(
				true,
			);
		}
		expect(checkRateLimit("203.0.113.4")).toBe(false);
	});

	it("criterion 2: a new window starts at the request that opened it", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		checkRateLimit("203.0.113.4");
		vi.setSystemTime(WINDOW_MS + 1);
		// Opens a new window ending at 2 * WINDOW_MS + 1.
		expect(checkRateLimit("203.0.113.4")).toBe(true);
		for (let request = 2; request <= MAX_REQUESTS; request++) {
			checkRateLimit("203.0.113.4");
		}
		vi.setSystemTime(2 * WINDOW_MS + 1);
		expect(checkRateLimit("203.0.113.4")).toBe(false);
		vi.setSystemTime(2 * WINDOW_MS + 2);
		expect(checkRateLimit("203.0.113.4")).toBe(true);
	});
});

describe("rateLimitEntryCount expiry (story 017, criterion 2)", () => {
	it("criterion 2: an entry is kept at exactly resetAt and evicted one millisecond later", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		checkRateLimit("203.0.113.4");
		vi.setSystemTime(WINDOW_MS);
		expect(rateLimitEntryCount()).toBe(1);
		vi.setSystemTime(WINDOW_MS + 1);
		expect(rateLimitEntryCount()).toBe(0);
	});

	it("criterion 2: evicts only the expired entries", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		checkRateLimit("203.0.113.4");
		vi.setSystemTime(10);
		checkRateLimit("198.51.100.1");
		vi.setSystemTime(WINDOW_MS + 1);
		expect(rateLimitEntryCount()).toBe(1);
		vi.setSystemTime(WINDOW_MS + 11);
		expect(rateLimitEntryCount()).toBe(0);
	});
});

describe("store cap (story 017, criterion 2)", () => {
	it("criterion 2: a full store still counts requests from keys it already holds", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		fillStore();
		expect(checkRateLimit("key-0")).toBe(true);
		expect(checkRateLimit("unseen")).toBe(false);
		expect(rateLimitEntryCount()).toBe(MAX_RATE_LIMIT_ENTRIES);
	});

	it("criterion 2: a full store evicts expired entries to make room for a new key", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		fillStore(0, 1);
		vi.setSystemTime(10);
		fillStore(1, MAX_RATE_LIMIT_ENTRIES - 1);
		expect(checkRateLimit("unseen")).toBe(false);

		// key-0 has expired, the rest have not: the new key takes key-0's place.
		vi.setSystemTime(WINDOW_MS + 1);
		expect(checkRateLimit("unseen")).toBe(true);
		expect(rateLimitEntryCount()).toBe(MAX_RATE_LIMIT_ENTRIES);
		// The store is full again, so another new key is rejected.
		expect(checkRateLimit("another")).toBe(false);
	});

	it("criterion 2: a full store with nothing expired at exactly resetAt rejects a new key", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		fillStore();
		vi.setSystemTime(WINDOW_MS);
		expect(checkRateLimit("unseen")).toBe(false);
		vi.setSystemTime(WINDOW_MS + 1);
		expect(checkRateLimit("unseen")).toBe(true);
		expect(rateLimitEntryCount()).toBe(1);
	});

	it("criterion 2: an expired key in a full store gets a fresh window", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		fillStore(0, 1);
		for (let request = 1; request < MAX_REQUESTS; request++) {
			checkRateLimit("key-0");
		}
		vi.setSystemTime(10);
		fillStore(1, MAX_RATE_LIMIT_ENTRIES - 1);
		expect(checkRateLimit("key-0")).toBe(false);
		vi.setSystemTime(WINDOW_MS + 1);
		expect(checkRateLimit("key-0")).toBe(true);
		expect(rateLimitEntryCount()).toBe(MAX_RATE_LIMIT_ENTRIES);
	});
});

describe("clearRateLimitStore (story 017, criterion 2)", () => {
	it("criterion 2: empties the store and resets every key's count", () => {
		vi.useFakeTimers();
		vi.setSystemTime(0);
		for (let request = 0; request <= MAX_REQUESTS; request++) {
			checkRateLimit("203.0.113.4");
		}
		expect(checkRateLimit("203.0.113.4")).toBe(false);
		expect(rateLimitEntryCount()).toBe(1);

		clearRateLimitStore();
		expect(rateLimitEntryCount()).toBe(0);
		expect(checkRateLimit("203.0.113.4")).toBe(true);
	});
});
