import {
	SSEStream,
	type SSEConnectionStatus,
} from "#lib/workers/sse-client.svelte.ts";
import { createSubscriber } from "svelte/reactivity";
import { eventBus } from "../lib/event-bus.ts";
import { eventRouter } from "../lib/event-router.ts";
import type { EventPayloadMap } from "../schemas.ts";
import type { EventType } from "../types.ts";

export type SubscribeEventProps<T extends EventType> = {
	type: T;
	handler: (event: EventPayloadMap[T]) => void;
};

export type SubscribeEventStateProps<T extends EventType> = {
	type: T;
	initialState?: EventPayloadMap[T];
};

/**
 * Global singleton SSEStream that validates incoming messages via `eventRouter`
 * and dispatches typed payloads to `eventBus` (including `"connection:status"`).
 */
export const appEventStream = new SSEStream<string>({
	url: "/api/stream",
	onOpen: () => {
		eventBus.emit("connection:status", { status: true });
	},
	onMessage: (raw) => {
		eventRouter(raw, eventBus);
	},
	onError: () => {
		eventBus.emit("connection:status", { status: false });
	},
});

/**
 * Reactive class for subscribing to a specific typed SSE event using `createSubscriber`.
 *
 * Reading `.current` in a template, `$derived`, or `$effect` automatically
 * subscribes to the event on `eventBus` and ensures the underlying `SSEStream`
 * is active, then cleans up when all subscribers unmount.
 */
export class SubscribedEventState<T extends EventType> {
	#subscribe: () => void;
	#current: EventPayloadMap[T] | undefined;

	constructor(type: T, initialState?: EventPayloadMap[T]) {
		this.#current = initialState;

		this.#subscribe = createSubscriber((update) => {
			// Touch appEventStream.status inside the subscriber effect so the
			// SharedWorker SSE connection is kept alive while any listener is active.
			void appEventStream.status;

			const unsubscribe = eventBus.on(type, (payload) => {
				this.#current = payload;
				update();
			});

			return () => {
				unsubscribe();
			};
		});
	}

	get current(): EventPayloadMap[T] | undefined {
		this.#subscribe();
		return this.#current;
	}

	get connectionStatus(): SSEConnectionStatus {
		return appEventStream.status;
	}
}

/**
 * Returns a reactive state container (`{ readonly current: EventPayloadMap[T] | undefined }`)
 * for a given `EventType`.
 *
 * ```svelte
 * <script lang="ts">
 *   const sessionUpdate = useSubscribeEventState({ type: "chat-session:update" });
 * </script>
 *
 * {#if sessionUpdate.current}
 *   <p>{sessionUpdate.current.title}</p>
 * {/if}
 * ```
 */
export const useSubscribeEventState = <T extends EventType>({
	type,
	initialState,
}: SubscribeEventStateProps<T>): SubscribedEventState<T> => {
	return new SubscribedEventState(type, initialState);
};

/**
 * Subscribes a callback handler to a typed `EventType` for the lifetime of the
 * enclosing component or effect scope, and ensures the `SSEStream` is active.
 */
export const useSubscribeEvent = <T extends EventType>({
	type,
	handler,
}: SubscribeEventProps<T>): void => {
	// Reading `status` keeps the shared SSE connection alive while this scope
	// lives. It's a separate effect so status changes don't resubscribe below.
	$effect(() => {
		void appEventStream.status;
	});

	$effect(() => eventBus.on(type, (payload) => handler(payload)));
};
