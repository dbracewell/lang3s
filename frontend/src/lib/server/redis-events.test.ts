import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { sseEmitter } from "#lib/features/common/events/lib/event-emitter.ts";
import type { EventMessage } from "#lib/features/common/events/schemas.ts";

const redisMock = vi.hoisted(() => {
	class FakeRedis {
		readonly options: unknown;
		readonly listeners = new Map<
			string,
			Array<(...args: unknown[]) => void>
		>();
		subscribeImpl: (...channels: string[]) => Promise<unknown> = async () =>
			1;
		readonly subscribe = vi.fn((...channels: string[]) =>
			this.subscribeImpl(...channels),
		);
		readonly disconnect = vi.fn();
		readonly on = vi.fn(
			(event: string, listener: (...args: unknown[]) => void) => {
				const list = this.listeners.get(event) ?? [];
				list.push(listener);
				this.listeners.set(event, list);
				return this;
			},
		);

		constructor(options: unknown) {
			this.options = options;
			instances.push(this);
		}

		emitEvent(event: string, ...args: unknown[]) {
			for (const listener of this.listeners.get(event) ?? []) {
				listener(...args);
			}
		}
	}

	const instances: FakeRedis[] = [];
	return { instances, FakeRedis };
});

vi.mock("$app/env/private", () => ({
	REDIS_HOST: "redis.internal",
	EVENTS_CHANNEL: "lang3s-events-test",
}));

vi.mock("ioredis", () => ({
	default: redisMock.FakeRedis,
}));

import {
	ensureRedisEventSubscriber,
	handleRedisEventMessage,
	redisRetryDelay,
	stopRedisEventSubscriber,
	type RedisSubscriberClient,
} from "./redis-events.ts";

let emitted: EventMessage[] = [];
let stopListening: () => void = () => {};

beforeEach(() => {
	redisMock.instances.length = 0;
	stopRedisEventSubscriber();
	emitted = [];
	const listener = (message: EventMessage) => emitted.push(message);
	sseEmitter.on("message", listener);
	stopListening = () => sseEmitter.off("message", listener);
});

afterEach(() => {
	stopListening();
	stopRedisEventSubscriber();
	vi.restoreAllMocks();
});

describe("redisRetryDelay", () => {
	it("backs off linearly and caps at 5000ms", () => {
		expect(redisRetryDelay(1)).toBe(250);
		expect(redisRetryDelay(4)).toBe(1000);
		expect(redisRetryDelay(20)).toBe(5000);
		expect(redisRetryDelay(100)).toBe(5000);
	});
});

describe("handleRedisEventMessage", () => {
	it("emits validated user-scoped and broadcast events on sseEmitter", () => {
		const userEvent: EventMessage = {
			type: "job:update",
			userId: "user-1",
			payload: { id: 42 },
		};
		const broadcastEvent: EventMessage = {
			type: "analytics:update",
			payload: { ready: true },
		};

		expect(handleRedisEventMessage(JSON.stringify(userEvent))).toBe(true);
		expect(handleRedisEventMessage(JSON.stringify(broadcastEvent))).toBe(
			true,
		);
		expect(emitted).toEqual([userEvent, broadcastEvent]);
	});

	it("rejects invalid JSON without emitting", () => {
		const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});

		expect(handleRedisEventMessage("{bad json")).toBe(false);
		expect(emitted).toEqual([]);
		expect(errSpy).toHaveBeenCalledWith(
			"[Redis Events] Invalid JSON",
			"{bad json",
		);
	});

	it("rejects messages failing EventMessageSchema without emitting", () => {
		const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});

		expect(
			handleRedisEventMessage(JSON.stringify({ payload: { a: 1 } })),
		).toBe(false);
		expect(
			handleRedisEventMessage(
				JSON.stringify({ type: 123, payload: null }),
			),
		).toBe(false);
		expect(emitted).toEqual([]);
		expect(errSpy).toHaveBeenCalledTimes(2);
	});
});

describe("ensureRedisEventSubscriber & stopRedisEventSubscriber", () => {
	it("constructs default ioredis client with REDIS_HOST and retry settings, and subscribes once", () => {
		const first = ensureRedisEventSubscriber();
		const second = ensureRedisEventSubscriber();

		expect(first).toBe(second);
		expect(redisMock.instances).toHaveLength(1);
		const instance = redisMock.instances[0];
		expect(instance.options).toEqual({
			host: "redis.internal",
			maxRetriesPerRequest: null,
			retryStrategy: redisRetryDelay,
		});
		expect(instance.subscribe).toHaveBeenCalledTimes(1);
		expect(instance.subscribe).toHaveBeenCalledWith("lang3s-events-test");
	});

	it("forwards messages from EVENTS_CHANNEL to sseEmitter and ignores other channels", () => {
		ensureRedisEventSubscriber();
		const instance = redisMock.instances[0];

		const event: EventMessage = {
			type: "job:update",
			userId: "user-9",
			payload: { id: 7 },
		};
		instance.emitEvent(
			"message",
			"other-channel",
			JSON.stringify({ type: "ignored", payload: {} }),
		);
		instance.emitEvent(
			"message",
			"lang3s-events-test",
			JSON.stringify(event),
		);

		expect(emitted).toEqual([event]);
	});

	it("logs error events and subscription failures without throwing", async () => {
		const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});
		const subError = new Error("subscribe failed");
		const customClient = new redisMock.FakeRedis({});
		customClient.subscribeImpl = async () => {
			throw subError;
		};

		ensureRedisEventSubscriber(
			() => customClient as unknown as RedisSubscriberClient,
		);
		const connError = new Error("connection lost");
		customClient.emitEvent("error", connError);

		await vi.waitFor(() => {
			expect(errSpy).toHaveBeenCalledWith("[Redis Events]", connError);
			expect(errSpy).toHaveBeenCalledWith(
				"[Redis Events] Failed to subscribe",
				subError,
			);
		});
	});

	it("disconnects and clears singleton on stopRedisEventSubscriber", () => {
		stopRedisEventSubscriber();
		expect(redisMock.instances).toHaveLength(0);

		ensureRedisEventSubscriber();
		const first = redisMock.instances[0];
		stopRedisEventSubscriber();

		expect(first.disconnect).toHaveBeenCalledTimes(1);
		// Calling stop again is a no-op.
		stopRedisEventSubscriber();
		expect(first.disconnect).toHaveBeenCalledTimes(1);

		// Subsequent ensure creates a fresh subscriber.
		ensureRedisEventSubscriber();
		expect(redisMock.instances).toHaveLength(2);
	});
});
