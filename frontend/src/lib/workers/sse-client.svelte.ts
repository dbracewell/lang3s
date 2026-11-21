import { on } from "svelte/events";
import { createSubscriber } from "svelte/reactivity";
import SharedSSEWorker from "#lib/workers/sse-worker.ts?sharedworker";
import type {
	SSEClientCommand,
	SSEWorkerMessage,
} from "#lib/workers/sse-worker.ts";

export type SSEConnectionStatus =
	"idle" | "connecting" | "open" | "error" | "unsupported";

export interface SSEStreamOptions<T = string> {
	/** Stream endpoint URL (defaults to `"/api/stream"`). */
	url?: string;
	/** Optional parser for incoming `event.data` payloads (e.g. `JSON.parse`). */
	parse?: (raw: string) => T;
	/** Optional callback invoked when the SSE stream opens. */
	onOpen?: () => void;
	/** Optional callback invoked whenever a new message arrives. */
	onMessage?: (data: T) => void;
	/** Optional callback invoked when an SSE error occurs. */
	onError?: (error: string) => void;
}

/**
 * Reactive SharedWorker SSE client using Svelte 5's `createSubscriber`.
 *
 * The SharedWorker connection is lazily started when `lastMessage`, `status`,
 * or `error` is read inside a reactive context (such as a template expression,
 * `$derived`, or `$effect`), and automatically cleaned up (`unload`) when all
 * subscribers are destroyed or the tab unloads.
 */
export class SSEStream<T = string> {
	#subscribe: () => void;
	#lastMessage: T | null = null;
	#status: SSEConnectionStatus = "idle";
	#error: string | null = null;
	#url?: string;
	#parse: (raw: string) => T;
	#onOpen?: () => void;
	#onMessage?: (data: T) => void;
	#onError?: (error: string) => void;

	constructor(options: SSEStreamOptions<T> = {}) {
		this.#url = options.url;
		this.#parse = options.parse ?? ((raw: string) => raw as unknown as T);
		this.#onOpen = options.onOpen;
		this.#onMessage = options.onMessage;
		this.#onError = options.onError;

		this.#subscribe = createSubscriber((update) => {
			const url = this.#url ?? "/api/stream";

			if (typeof SharedWorker === "undefined") {
				this.#status = "connecting";
				this.#error = null;
				update();

				let eventSource: EventSource | null = null;
				let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
				let closed = false;

				const connectFallback = () => {
					if (closed) return;
					eventSource = new EventSource(url);

					eventSource.onopen = () => {
						this.#status = "open";
						this.#error = null;
						this.#onOpen?.();
						update();
					};

					eventSource.onmessage = (event: MessageEvent<string>) => {
						try {
							const parsed = this.#parse(event.data);
							this.#lastMessage = parsed;
							this.#status = "open";
							this.#error = null;
							this.#onMessage?.(parsed);
							update();
						} catch (err) {
							this.#error =
								err instanceof Error
									? err.message
									: "Failed to parse SSE message";
							this.#onError?.(this.#error);
							update();
						}
					};

					eventSource.onerror = () => {
						this.#status = "error";
						this.#error = "SSE error";
						this.#onError?.("SSE error");
						update();

						eventSource?.close();
						eventSource = null;

						if (!closed) {
							reconnectTimer = setTimeout(() => {
								reconnectTimer = null;
								connectFallback();
							}, 2000);
						}
					};
				};

				connectFallback();

				return () => {
					closed = true;
					if (reconnectTimer !== null) {
						clearTimeout(reconnectTimer);
					}
					eventSource?.close();
					this.#status = "idle";
				};
			}

			this.#status = "connecting";
			this.#error = null;
			update();

			const worker = new SharedSSEWorker();
			const port = worker.port;
			const handleMessage = (event: MessageEvent<SSEWorkerMessage>) => {
				const payload = event.data;
				if (payload.type === "open") {
					this.#status = "open";
					this.#error = null;
					this.#onOpen?.();
					update();
				} else if (payload.type === "message") {
					try {
						const parsed = this.#parse(payload.data);
						this.#lastMessage = parsed;
						this.#status = "open";
						this.#error = null;
						this.#onMessage?.(parsed);
						update();
					} catch (err) {
						this.#error =
							err instanceof Error
								? err.message
								: "Failed to parse SSE message";
						this.#onError?.(this.#error);
						update();
					}
				} else if (payload.type === "error") {
					this.#status = "error";
					this.#error = payload.data;
					this.#onError?.(payload.data);
					update();
				}
			};

			port.addEventListener("message", handleMessage);
			port.start();

			if (this.#url) {
				const cmd: SSEClientCommand = {
					type: "connect",
					url: this.#url,
				};
				port.postMessage(cmd);
			}

			let unloaded = false;
			const sendUnload = () => {
				if (unloaded) return;
				unloaded = true;
				const cmd: SSEClientCommand = { type: "unload" };
				port.postMessage(cmd);
				port.close();
			};

			const offBeforeUnload = on(window, "beforeunload", sendUnload);

			return () => {
				port.removeEventListener("message", handleMessage);
				offBeforeUnload();
				sendUnload();
				this.#status = "idle";
			};
		});
	}

	get lastMessage(): T | null {
		this.#subscribe();
		return this.#lastMessage;
	}

	get status(): SSEConnectionStatus {
		this.#subscribe();
		return this.#status;
	}

	get error(): string | null {
		this.#subscribe();
		return this.#error;
	}
}
