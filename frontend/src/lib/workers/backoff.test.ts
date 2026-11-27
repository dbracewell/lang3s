import { afterEach, describe, expect, it, vi } from "vitest";
import {
	INITIAL_RECONNECT_DELAY_MS,
	MAX_RECONNECT_DELAY_MS,
	reconnectDelay,
} from "#lib/workers/backoff.ts";

// Story 027-sse-session-lifecycle, criterion 3: exponential reconnect backoff that starts
// at 2 seconds, caps at 60 seconds, and adds "equal jitter" (half fixed, half random).

afterEach(() => {
	vi.restoreAllMocks();
});

describe("reconnect backoff constants (criterion 3)", () => {
	it("criterion 3: the initial delay is 2 seconds", () => {
		expect(INITIAL_RECONNECT_DELAY_MS).toBe(2000);
	});

	it("criterion 3: the delay is capped at 60 seconds", () => {
		expect(MAX_RECONNECT_DELAY_MS).toBe(60_000);
	});
});

describe("reconnectDelay (criterion 3)", () => {
	it.each([
		[0, 2000],
		[1, 4000],
		[2, 8000],
		[3, 16_000],
		[4, 32_000],
		[5, 60_000],
		[6, 60_000],
		[10, 60_000],
	])(
		"criterion 3: attempt %i with random()=1 waits the full step of %i ms",
		(attempt, expected) => {
			expect(reconnectDelay(attempt, () => 1)).toBe(expected);
		},
	);

	it.each([
		[0, 1000],
		[1, 2000],
		[2, 4000],
		[3, 8000],
		[4, 16_000],
		[5, 30_000],
		[9, 30_000],
	])(
		"criterion 3 (jitter): attempt %i with random()=0 waits half the step, %i ms",
		(attempt, expected) => {
			expect(reconnectDelay(attempt, () => 0)).toBe(expected);
		},
	);

	it.each([
		[0, 1500],
		[1, 3000],
		[2, 6000],
		[5, 45_000],
	])(
		"criterion 3 (jitter): attempt %i with random()=0.5 waits %i ms",
		(attempt, expected) => {
			expect(reconnectDelay(attempt, () => 0.5)).toBe(expected);
		},
	);

	it("criterion 3 (jitter): random()=0.25 on attempt 2 gives 4000 + 0.25 * 4000", () => {
		expect(reconnectDelay(2, () => 0.25)).toBe(5000);
	});

	it.each([50, 1024, 1_000_000, Number.MAX_SAFE_INTEGER])(
		"criterion 3 (cap): attempt %i never exceeds 60 seconds and stays finite",
		(attempt) => {
			const high = reconnectDelay(attempt, () => 1);
			const low = reconnectDelay(attempt, () => 0);
			expect(high).toBe(60_000);
			expect(low).toBe(30_000);
			expect(Number.isFinite(high)).toBe(true);
		},
	);

	it("criterion 3: every delay stays within [step/2, step] and never above 60 seconds", () => {
		for (let attempt = 0; attempt < 20; attempt++) {
			const step = Math.min(2000 * 2 ** attempt, 60_000);
			for (const r of [0, 0.1, 0.33, 0.5, 0.9, 0.999_999]) {
				const delay = reconnectDelay(attempt, () => r);
				expect(delay).toBeGreaterThanOrEqual(step / 2);
				expect(delay).toBeLessThanOrEqual(step);
				expect(delay).toBeLessThanOrEqual(MAX_RECONNECT_DELAY_MS);
			}
		}
	});

	it("criterion 3 (jitter): defaults to Math.random", () => {
		const random = vi.spyOn(Math, "random").mockReturnValue(1);
		expect(reconnectDelay(0)).toBe(2000);
		random.mockReturnValue(0);
		expect(reconnectDelay(0)).toBe(1000);
		expect(random).toHaveBeenCalled();
	});

	it("criterion 3: grows monotonically with the attempt for a fixed random value", () => {
		let previous = 0;
		for (let attempt = 0; attempt < 10; attempt++) {
			const delay = reconnectDelay(attempt, () => 1);
			expect(delay).toBeGreaterThanOrEqual(previous);
			previous = delay;
		}
	});
});
