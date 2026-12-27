import { registerShutdown } from "#lib/server/shutdown.ts";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Story 180-frontend-node-server, criterion 8. The new signal listeners are called directly: a real signal would
// stop the test process.

const mocks = vi.hoisted(() => ({
	closeSseStreams: vi.fn(),
	stopRedisEventSubscriber: vi.fn(),
}));

vi.mock("#lib/features/common/events/lib/event-emitter.ts", () => ({
	closeSseStreams: mocks.closeSseStreams,
}));

vi.mock("#lib/server/redis-events.ts", () => ({
	stopRedisEventSubscriber: mocks.stopRedisEventSubscriber,
}));

const SIGNALS = ["SIGTERM", "SIGINT"] as const;
type Listener = (...args: unknown[]) => void;

const listeners = (signal: NodeJS.Signals) =>
	process.listeners(signal) as unknown as Listener[];

let before: Map<NodeJS.Signals, Listener[]>;
const added = (signal: NodeJS.Signals) =>
	listeners(signal).filter((l) => !before.get(signal)!.includes(l));

beforeEach(() => {
	before = new Map(SIGNALS.map((signal) => [signal, listeners(signal)]));
	vi.useFakeTimers();
	vi.spyOn(process, "exit").mockImplementation((() => {}) as never);
});

afterEach(() => {
	for (const signal of SIGNALS) {
		for (const listener of added(signal)) {
			process.removeListener(signal, listener);
		}
	}
	vi.useRealTimers();
	vi.restoreAllMocks();
	vi.clearAllMocks();
});

describe("registerShutdown", () => {
	it.each(SIGNALS)(
		"on %s closes streams and Redis at once, and exits after 8 seconds if still running",
		(signal) => {
			const setTimeoutSpy = vi.spyOn(globalThis, "setTimeout");
			registerShutdown();
			expect(added(signal)).toHaveLength(1);
			expect(mocks.closeSseStreams).not.toHaveBeenCalled();
			expect(mocks.stopRedisEventSubscriber).not.toHaveBeenCalled();
			expect(vi.getTimerCount()).toBe(0);

			added(signal)[0](signal);

			expect(mocks.closeSseStreams).toHaveBeenCalledTimes(1);
			expect(mocks.stopRedisEventSubscriber).toHaveBeenCalledTimes(1);
			// The timer must not itself keep a drained process alive.
			expect(setTimeoutSpy).toHaveBeenCalledTimes(1);
			expect(setTimeoutSpy.mock.results[0].value.hasRef()).toBe(false);

			vi.advanceTimersByTime(7_999);
			expect(process.exit).not.toHaveBeenCalled();
			vi.advanceTimersByTime(1);
			expect(process.exit).toHaveBeenCalledExactlyOnceWith(0);
		},
	);
});
