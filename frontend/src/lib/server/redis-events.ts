import { sseEmitter } from "#lib/features/common/events/lib/event-emitter.ts";
import { EventMessageSchema } from "#lib/features/common/events/schemas.ts";
import { EVENTS_CHANNEL, REDIS_HOST } from "$app/env/private";
import Redis from "ioredis";

export interface RedisSubscriberClient {
	on(
		event: "message",
		listener: (channel: string, message: string) => void,
	): unknown;
	on(event: "error", listener: (err: Error) => void): unknown;
	subscribe(...channels: string[]): Promise<unknown>;
	disconnect(): void;
}

const globalForRedis = globalThis as typeof globalThis & {
	__lang3sRedisEventSubscriber?: RedisSubscriberClient;
};

export function redisRetryDelay(times: number): number {
	return Math.min(times * 250, 5_000);
}

export function handleRedisEventMessage(raw: string): boolean {
	let parsed: unknown;
	try {
		parsed = JSON.parse(raw);
	} catch {
		console.error("[Redis Events] Invalid JSON", raw);
		return false;
	}

	const result = EventMessageSchema.safeParse(parsed);
	if (!result.success) {
		console.error("[Redis Events] Invalid event message", result.error);
		return false;
	}

	sseEmitter.emit("message", result.data);
	return true;
}

function defaultCreateClient(host: string): RedisSubscriberClient {
	return new Redis({
		host,
		maxRetriesPerRequest: null,
		retryStrategy: redisRetryDelay,
	});
}

export function ensureRedisEventSubscriber(
	createClient: (host: string) => RedisSubscriberClient = defaultCreateClient,
): RedisSubscriberClient {
	if (globalForRedis.__lang3sRedisEventSubscriber) {
		return globalForRedis.__lang3sRedisEventSubscriber;
	}

	const client = createClient(REDIS_HOST);
	client.on("error", (err) => {
		console.error("[Redis Events]", err);
	});
	client.on("message", (channel, message) => {
		if (channel === EVENTS_CHANNEL) {
			handleRedisEventMessage(message);
		}
	});
	void client.subscribe(EVENTS_CHANNEL).catch((err) => {
		console.error("[Redis Events] Failed to subscribe", err);
	});

	globalForRedis.__lang3sRedisEventSubscriber = client;
	return client;
}

export function stopRedisEventSubscriber(): void {
	const client = globalForRedis.__lang3sRedisEventSubscriber;
	if (!client) return;
	delete globalForRedis.__lang3sRedisEventSubscriber;
	client.disconnect();
}
