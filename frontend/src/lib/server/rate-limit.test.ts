import {
	createRateLimiter,
	installLimiter,
	loginEmailLimiter,
	loginIpLimiter,
	RATE_LIMIT_MESSAGE,
	verifyLimiter,
} from "#lib/server/rate-limit.ts";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Story 025-auth-rate-limits, criterion 6 (fake clock) for the shared limiter behind criteria 1 to 5. The limiter
// is a sliding window over hit timestamps read from `Date.now()`, so the fake clock controls it.

const T0 = new Date("2026-01-01T00:00:00.000Z").getTime();
const WINDOW = 60_000;

function at(offsetMs: number): void {
	vi.setSystemTime(T0 + offsetMs);
}

function hitTimes(
	limiter: { hit(key: string): void },
	key: string,
	n: number,
): void {
	for (let i = 0; i < n; i++) limiter.hit(key);
}

beforeEach(() => {
	vi.useFakeTimers({ toFake: ["Date"] });
	at(0);
	installLimiter.reset();
	verifyLimiter.reset();
});

afterEach(() => {
	vi.useRealTimers();
});

describe("createRateLimiter: the limit boundary", () => {
	it("is not limited for a key that was never hit", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		expect(limiter.isLimited("ip:1.2.3.4")).toBe(false);
	});

	it("is not limited after max - 1 hits", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		hitTimes(limiter, "k", 4);
		expect(limiter.isLimited("k")).toBe(false);
	});

	it("is limited after max hits", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		hitTimes(limiter, "k", 5);
		expect(limiter.isLimited("k")).toBe(true);
	});

	it("stays limited after more than max hits", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		hitTimes(limiter, "k", 12);
		expect(limiter.isLimited("k")).toBe(true);
	});

	it("does not count isLimited calls as hits", () => {
		const limiter = createRateLimiter({ max: 2, windowMs: WINDOW });
		limiter.hit("k");
		for (let i = 0; i < 10; i++) limiter.isLimited("k");
		expect(limiter.isLimited("k")).toBe(false);
	});

	it("honours a max of 1", () => {
		const limiter = createRateLimiter({ max: 1, windowMs: WINDOW });
		expect(limiter.isLimited("k")).toBe(false);
		limiter.hit("k");
		expect(limiter.isLimited("k")).toBe(true);
	});
});

describe("createRateLimiter: the sliding window", () => {
	it("is still limited 59_999ms after the oldest hit", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		hitTimes(limiter, "k", 5);
		at(59_999);
		expect(limiter.isLimited("k")).toBe(true);
	});

	it("is no longer limited 60_000ms after the oldest hit", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		hitTimes(limiter, "k", 5);
		at(60_000);
		expect(limiter.isLimited("k")).toBe(false);
	});

	it("frees one slot as each hit ages out, not the whole window at once", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		for (let i = 0; i < 5; i++) {
			at(i * 10_000);
			limiter.hit("k");
		}
		at(59_999);
		expect(limiter.isLimited("k")).toBe(true);

		// The hit at 0 ages out; 4 remain (10s, 20s, 30s, 40s).
		at(60_000);
		expect(limiter.isLimited("k")).toBe(false);

		// One more hit makes 5 inside the window again.
		limiter.hit("k");
		expect(limiter.isLimited("k")).toBe(true);

		// The hit at 10s is still in the window at 69_999 and out at 70_000.
		at(69_999);
		expect(limiter.isLimited("k")).toBe(true);
		at(70_000);
		expect(limiter.isLimited("k")).toBe(false);
	});

	it("starts counting afresh once every hit has aged out", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		hitTimes(limiter, "k", 5);
		at(120_000);
		hitTimes(limiter, "k", 4);
		expect(limiter.isLimited("k")).toBe(false);
		limiter.hit("k");
		expect(limiter.isLimited("k")).toBe(true);
	});

	it("uses the configured window length", () => {
		const limiter = createRateLimiter({ max: 2, windowMs: 1_000 });
		hitTimes(limiter, "k", 2);
		at(999);
		expect(limiter.isLimited("k")).toBe(true);
		at(1_000);
		expect(limiter.isLimited("k")).toBe(false);
	});
});

describe("createRateLimiter: keys and reset", () => {
	it("keeps keys independent", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		hitTimes(limiter, "ip:1.1.1.1", 5);
		hitTimes(limiter, "ip:2.2.2.2", 4);
		expect(limiter.isLimited("ip:1.1.1.1")).toBe(true);
		expect(limiter.isLimited("ip:2.2.2.2")).toBe(false);
		expect(limiter.isLimited("email:a@example.com")).toBe(false);
	});

	it("keeps separate limiters independent", () => {
		const a = createRateLimiter({ max: 1, windowMs: WINDOW });
		const b = createRateLimiter({ max: 1, windowMs: WINDOW });
		a.hit("k");
		expect(a.isLimited("k")).toBe(true);
		expect(b.isLimited("k")).toBe(false);
	});

	it("reset clears every key", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		hitTimes(limiter, "a", 5);
		hitTimes(limiter, "b", 5);
		limiter.reset();
		expect(limiter.isLimited("a")).toBe(false);
		expect(limiter.isLimited("b")).toBe(false);
		expect(limiter.size()).toBe(0);
	});

	it("counts afresh after reset", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		hitTimes(limiter, "a", 5);
		limiter.reset();
		hitTimes(limiter, "a", 4);
		expect(limiter.isLimited("a")).toBe(false);
		limiter.hit("a");
		expect(limiter.isLimited("a")).toBe(true);
	});
});

describe("createRateLimiter: bounded memory", () => {
	it("tracks one entry per hit key", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		expect(limiter.size()).toBe(0);
		limiter.hit("a");
		limiter.hit("a");
		limiter.hit("b");
		expect(limiter.size()).toBe(2);
	});

	it("never holds more than maxKeys keys and does not throw when it evicts", () => {
		const limiter = createRateLimiter({
			max: 5,
			windowMs: WINDOW,
			maxKeys: 3,
		});
		expect(() => {
			for (let i = 0; i < 50; i++) {
				limiter.hit(`ip:10.0.0.${i}`);
				expect(limiter.size()).toBeLessThanOrEqual(3);
			}
		}).not.toThrow();
		expect(limiter.size()).toBeLessThanOrEqual(3);
	});

	it("still tracks the newest key after evicting", () => {
		const limiter = createRateLimiter({
			max: 1,
			windowMs: WINDOW,
			maxKeys: 2,
		});
		for (let i = 0; i < 10; i++) {
			at(i);
			limiter.hit(`k${i}`);
		}
		expect(limiter.isLimited("k9")).toBe(true);
	});

	it("prunes keys whose hits have all expired", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		for (let i = 0; i < 10; i++) limiter.hit(`old-${i}`);
		expect(limiter.size()).toBe(10);
		at(WINDOW);
		limiter.hit("new");
		expect(limiter.size()).toBe(1);
	});
});

describe("createRateLimiter: eviction order and bounds (review T2)", () => {
	it("prunes an expired key but keeps a key that was hit again inside the window", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		at(0);
		limiter.hit("a");
		at(10_000);
		limiter.hit("b");
		at(50_000);
		limiter.hit("a");
		expect(limiter.size()).toBe(2);

		// At 70s, b's only hit (10s) has expired; a's latest hit (50s) has not.
		at(70_000);
		limiter.hit("c");
		expect(limiter.size()).toBe(2);
		limiter.hit("a");
		limiter.hit("a");
		limiter.hit("a");
		limiter.hit("a");
		// a holds 50s, 70s x4 = 5 hits: still tracked, so limited.
		expect(limiter.isLimited("a")).toBe(true);
	});

	it("with maxKeys 2 and nothing expired, evicts the least recently hit key", () => {
		const limiter = createRateLimiter({
			max: 1,
			windowMs: WINDOW,
			maxKeys: 2,
		});
		at(0);
		limiter.hit("a");
		at(1_000);
		limiter.hit("b");
		at(2_000);
		limiter.hit("a");
		at(3_000);
		limiter.hit("c");
		expect(limiter.size()).toBe(2);
		expect(limiter.isLimited("a")).toBe(true);
		expect(limiter.isLimited("c")).toBe(true);
		expect(limiter.isLimited("b")).toBe(false);
	});

	it("holds exactly maxKeys keys after more distinct keys are inserted", () => {
		const limiter = createRateLimiter({
			max: 5,
			windowMs: WINDOW,
			maxKeys: 3,
		});
		for (let i = 0; i < 5; i++) {
			at(i);
			limiter.hit(`k${i}`);
		}
		expect(limiter.size()).toBe(3);
	});
});

// Review C1: `tryAcquire` checks every key and records a hit on each in one synchronous step, so concurrent
// callers cannot all pass a stale check. The returned `release` removes exactly the hits it recorded.
describe("createRateLimiter: tryAcquire (review C1)", () => {
	it("returns a release function and records a hit on the key", () => {
		const limiter = createRateLimiter({ max: 2, windowMs: WINDOW });
		const release = limiter.tryAcquire(["k"]);
		expect(typeof release).toBe("function");
		expect(limiter.size()).toBe(1);
		expect(limiter.tryAcquire(["k"])).not.toBeNull();
		expect(limiter.isLimited("k")).toBe(true);
	});

	it("counts acquired hits like normal hits", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		limiter.hit("k");
		limiter.hit("k");
		limiter.tryAcquire(["k"]);
		limiter.tryAcquire(["k"]);
		expect(limiter.isLimited("k")).toBe(false);
		limiter.tryAcquire(["k"]);
		expect(limiter.isLimited("k")).toBe(true);
	});

	it("returns null once the key is limited and records nothing", () => {
		const limiter = createRateLimiter({ max: 5, windowMs: WINDOW });
		for (let i = 0; i < 5; i++) {
			expect(limiter.tryAcquire(["k"])).not.toBeNull();
		}
		expect(limiter.tryAcquire(["k"])).toBeNull();
		expect(limiter.tryAcquire(["k"])).toBeNull();

		// Only the 5 acquired hits exist: once they age out the key is free with a full budget again.
		at(WINDOW);
		for (let i = 0; i < 5; i++) {
			expect(limiter.tryAcquire(["k"])).not.toBeNull();
		}
		expect(limiter.tryAcquire(["k"])).toBeNull();
	});

	it("is limited by plain hits as well", () => {
		const limiter = createRateLimiter({ max: 3, windowMs: WINDOW });
		hitTimes(limiter, "k", 3);
		expect(limiter.tryAcquire(["k"])).toBeNull();
	});

	it("release removes the acquired hit", () => {
		const limiter = createRateLimiter({ max: 1, windowMs: WINDOW });
		const release = limiter.tryAcquire(["k"]);
		expect(limiter.isLimited("k")).toBe(true);
		release?.();
		expect(limiter.isLimited("k")).toBe(false);
		expect(limiter.tryAcquire(["k"])).not.toBeNull();
	});

	it("release removes only its own hit, so other hits on the same key survive", () => {
		const limiter = createRateLimiter({ max: 3, windowMs: WINDOW });
		limiter.hit("k");
		at(1_000);
		const release = limiter.tryAcquire(["k"]);
		at(2_000);
		limiter.tryAcquire(["k"]);
		expect(limiter.isLimited("k")).toBe(true);

		release?.();
		expect(limiter.isLimited("k")).toBe(false);
		limiter.hit("k");
		expect(limiter.isLimited("k")).toBe(true);
	});

	it("release removes one hit even when another hit has the same timestamp", () => {
		const limiter = createRateLimiter({ max: 3, windowMs: WINDOW });
		const first = limiter.tryAcquire(["k"]);
		limiter.tryAcquire(["k"]);
		limiter.tryAcquire(["k"]);
		expect(limiter.isLimited("k")).toBe(true);
		first?.();
		expect(limiter.isLimited("k")).toBe(false);
		// Two hits remain: one more makes three.
		limiter.hit("k");
		expect(limiter.isLimited("k")).toBe(true);
	});

	it("a second release is a no-op and does not remove other hits", () => {
		const limiter = createRateLimiter({ max: 2, windowMs: WINDOW });
		const release = limiter.tryAcquire(["k"]);
		limiter.hit("k");
		expect(limiter.isLimited("k")).toBe(true);
		release?.();
		expect(limiter.isLimited("k")).toBe(false);
		release?.();
		release?.();
		limiter.hit("k");
		expect(limiter.isLimited("k")).toBe(true);
	});

	it("an un-released hit ages out after windowMs like a normal hit", () => {
		const limiter = createRateLimiter({ max: 1, windowMs: WINDOW });
		limiter.tryAcquire(["k"]);
		at(WINDOW - 1);
		expect(limiter.isLimited("k")).toBe(true);
		expect(limiter.tryAcquire(["k"])).toBeNull();
		at(WINDOW);
		expect(limiter.isLimited("k")).toBe(false);
		expect(limiter.tryAcquire(["k"])).not.toBeNull();
	});

	it("releasing after the hit has aged out does not throw or remove newer hits", () => {
		const limiter = createRateLimiter({ max: 1, windowMs: WINDOW });
		const stale = limiter.tryAcquire(["k"]);
		at(WINDOW);
		limiter.hit("k");
		expect(() => stale?.()).not.toThrow();
		expect(limiter.isLimited("k")).toBe(true);
	});

	it("acquires several keys all-or-nothing: one limited key refuses and records nothing on the others", () => {
		const limiter = createRateLimiter({ max: 2, windowMs: WINDOW });
		hitTimes(limiter, "ip:1.1.1.1", 2);
		expect(
			limiter.tryAcquire(["email:a@example.com", "ip:1.1.1.1"]),
		).toBeNull();
		expect(
			limiter.tryAcquire(["ip:1.1.1.1", "email:a@example.com"]),
		).toBeNull();
		expect(limiter.size()).toBe(1);

		// The email key still has its whole budget.
		expect(limiter.tryAcquire(["email:a@example.com"])).not.toBeNull();
		expect(limiter.tryAcquire(["email:a@example.com"])).not.toBeNull();
		expect(limiter.tryAcquire(["email:a@example.com"])).toBeNull();
	});

	it("acquires several keys at once and releases all of them together", () => {
		const limiter = createRateLimiter({ max: 1, windowMs: WINDOW });
		const release = limiter.tryAcquire(["a", "b"]);
		expect(release).not.toBeNull();
		expect(limiter.isLimited("a")).toBe(true);
		expect(limiter.isLimited("b")).toBe(true);
		release?.();
		expect(limiter.isLimited("a")).toBe(false);
		expect(limiter.isLimited("b")).toBe(false);
	});

	it("acquires with an empty key list without recording anything", () => {
		const limiter = createRateLimiter({ max: 1, windowMs: WINDOW });
		const release = limiter.tryAcquire([]);
		expect(release).not.toBeNull();
		expect(limiter.size()).toBe(0);
		expect(() => release?.()).not.toThrow();
	});
});

describe("RATE_LIMIT_MESSAGE (review D2)", () => {
	it("is the generic refusal message", () => {
		expect(RATE_LIMIT_MESSAGE).toBe("Too many attempts, try again later");
	});
});

describe("the app's limiter singletons", () => {
	beforeEach(() => {
		loginEmailLimiter.reset();
		loginIpLimiter.reset();
	});

	it.each([
		["loginEmailLimiter", loginEmailLimiter, 5],
		["loginIpLimiter", loginIpLimiter, 5],
		["installLimiter", installLimiter, 5],
		["verifyLimiter", verifyLimiter, 100],
	] as const)(
		"%s is limited once its configured maximum is reached",
		(_name, limiter, max) => {
			hitTimes(limiter, "ip:1.2.3.4", max - 1);
			expect(limiter.isLimited("ip:1.2.3.4")).toBe(false);
			limiter.hit("ip:1.2.3.4");
			expect(limiter.isLimited("ip:1.2.3.4")).toBe(true);
		},
	);

	it.each([
		["loginEmailLimiter", loginEmailLimiter, 5],
		["loginIpLimiter", loginIpLimiter, 5],
		["installLimiter", installLimiter, 5],
		["verifyLimiter", verifyLimiter, 100],
	] as const)("%s uses a 60s window", (_name, limiter, max) => {
		hitTimes(limiter, "k", max);
		at(59_999);
		expect(limiter.isLimited("k")).toBe(true);
		at(60_000);
		expect(limiter.isLimited("k")).toBe(false);
	});

	it("are distinct limiters", () => {
		hitTimes(loginEmailLimiter, "k", 5);
		expect(loginEmailLimiter.isLimited("k")).toBe(true);
		expect(loginIpLimiter.isLimited("k")).toBe(false);
		expect(installLimiter.isLimited("k")).toBe(false);
		expect(verifyLimiter.isLimited("k")).toBe(false);
	});

	// Review D1: email and IP keys live in separate maps, so a flood of distinct emails (which fills and evicts
	// the email map) can never evict an IP lockout.
	it("flooding loginEmailLimiter with distinct emails never touches loginIpLimiter or evicts an IP lockout", () => {
		hitTimes(loginIpLimiter, "ip:203.0.113.1", 5);
		expect(loginIpLimiter.isLimited("ip:203.0.113.1")).toBe(true);
		expect(loginIpLimiter.size()).toBe(1);

		for (let i = 0; i < 10_050; i++) {
			loginEmailLimiter.hit(`email:flood-${i}@example.com`);
		}
		expect(loginEmailLimiter.size()).toBeLessThanOrEqual(10_000);
		expect(loginIpLimiter.size()).toBe(1);
		expect(loginIpLimiter.isLimited("ip:203.0.113.1")).toBe(true);
	});

	it("loginEmailLimiter and loginIpLimiter support tryAcquire", () => {
		const email = loginEmailLimiter.tryAcquire(["email:a@example.com"]);
		const ip = loginIpLimiter.tryAcquire(["ip:203.0.113.1"]);
		expect(email).not.toBeNull();
		expect(ip).not.toBeNull();
		expect(loginEmailLimiter.size()).toBe(1);
		expect(loginIpLimiter.size()).toBe(1);
	});
});
