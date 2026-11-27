import { on } from "svelte/events";
import { createSubscriber } from "svelte/reactivity";
import { reconnectDelay } from "#lib/workers/backoff.ts";
import {
	openSseConnection,
	type SseConnection,
} from "#lib/workers/sse-connection.ts";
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

/** The live connection of one subscription: started on subscribe, stopped on unsubscribe. */
interface ActiveStream {
	signIn(userId: string): void;
	signOut(): void;
}

const DEFAULT_URL = "/api/stream";
const UNAUTHORIZED = "unauthorized";
const SSE_ERROR = "SSE error";

/** Posts `logout` through a short-lived worker port, so a tab with no subscriber still signs out. */
function postLogoutToWorker() {
	const port = new SharedSSEWorker().port;
	port.start();
	const logout: SSEClientCommand = { type: "logout" };
	const unload: SSEClientCommand = { type: "unload" };
	port.postMessage(logout);
	port.postMessage(unload);
}

/**
 * Reactive SharedWorker SSE client using Svelte 5's `createSubscriber`.
 *
 * The connection is lazily started when `lastMessage`, `status`, or `error` is read inside
 * a reactive context (such as a template expression, `$derived`, or `$effect`), and cleaned
 * up (`unload`) when all subscribers are destroyed or the tab unloads. It only connects
 * after `signIn(userId)`; `signOut()` closes the shared stream for every tab.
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
	#userId: string | null = null;
	#active: ActiveStream | null = null;

	constructor(options: SSEStreamOptions<T> = {}) {
		this.#url = options.url;
		this.#parse = options.parse ?? ((raw: string) => raw as unknown as T);
		this.#onOpen = options.onOpen;
		this.#onMessage = options.onMessage;
		this.#onError = options.onError;

		this.#subscribe = createSubscriber((update) => {
			const active =
				typeof SharedWorker === "undefined"
					? this.#startFallback(update)
					: this.#startWorker(update);
			this.#active = active.stream;
			if (this.#userId !== null) active.stream.signIn(this.#userId);

			return () => {
				this.#active = null;
				active.stop();
				this.#status = "idle";
			};
		});
	}

	/** Connects (or switches) the stream to `userId`. Also lifts a 401/403 stop. */
	signIn(userId: string): void {
		if (userId !== this.#userId) this.#lastMessage = null;
		this.#userId = userId;
		this.#active?.signIn(userId);
	}

	/** Closes the stream, cancels any reconnect, and tells the shared worker to log out. */
	signOut(): void {
		this.#userId = null;
		this.#lastMessage = null;
		if (this.#active) {
			this.#active.signOut();
		} else if (typeof SharedWorker !== "undefined") {
			postLogoutToWorker();
		}
	}

	#opened(update: () => void) {
		this.#status = "open";
		this.#error = null;
		this.#onOpen?.();
		update();
	}

	#received(raw: string, update: () => void) {
		try {
			const parsed = this.#parse(raw);
			this.#lastMessage = parsed;
			this.#status = "open";
			this.#error = null;
			this.#onMessage?.(parsed);
		} catch (err) {
			this.#error =
				err instanceof Error
					? err.message
					: "Failed to parse SSE message";
			this.#onError?.(this.#error);
		}
		update();
	}

	#failed(error: string, update: () => void) {
		this.#status = "error";
		this.#error = error;
		this.#onError?.(error);
		update();
	}

	#idle(update: () => void) {
		this.#status = "idle";
		update();
	}

	#startWorker(update: () => void) {
		const url = this.#url ?? DEFAULT_URL;
		const worker = new SharedSSEWorker();
		const port = worker.port;
		const send = (cmd: SSEClientCommand) => port.postMessage(cmd);
		/** The user this port last asked the worker to connect as. */
		let workerUser: string | null = null;

		const handleMessage = (event: MessageEvent<SSEWorkerMessage>) => {
			const payload = event.data;
			if (payload.type === "open") {
				this.#opened(update);
			} else if (payload.type === "message") {
				this.#received(payload.data, update);
			} else if (payload.type === "error") {
				this.#failed(payload.data, update);
			} else if (payload.type === "ping") {
				send({ type: "pong" });
			} else if (payload.type === "closed") {
				workerUser = null;
				this.#userId = null;
				this.#lastMessage = null;
				if (payload.reason === UNAUTHORIZED) {
					this.#failed(UNAUTHORIZED, update);
				} else {
					this.#idle(update);
				}
			}
		};

		port.addEventListener("message", handleMessage);
		port.start();

		let unloaded = false;
		const sendUnload = () => {
			if (unloaded) return;
			unloaded = true;
			send({ type: "unload" });
			port.close();
		};
		const offBeforeUnload = on(window, "beforeunload", sendUnload);

		return {
			stream: {
				signIn: (userId: string) => {
					// The worker answers with open (or closed/error); only show
					// "connecting" when not already open for this user.
					const switching = userId !== workerUser;
					workerUser = userId;
					if (this.#status !== "open" || switching) {
						this.#status = "connecting";
						this.#error = null;
						update();
					}
					send({ type: "connect", url, userId });
				},
				signOut: () => {
					workerUser = null;
					send({ type: "logout" });
					this.#idle(update);
				},
			},
			stop: () => {
				port.removeEventListener("message", handleMessage);
				offBeforeUnload();
				sendUnload();
			},
		};
	}

	#startFallback(update: () => void) {
		const url = this.#url ?? DEFAULT_URL;
		let connection: SseConnection | null = null;
		let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
		let attempt = 0;
		let currentUser: string | null = null;

		const close = () => {
			if (reconnectTimer !== null) {
				clearTimeout(reconnectTimer);
				reconnectTimer = null;
			}
			connection?.close();
			connection = null;
		};

		const open = () => {
			connection = openSseConnection(url, {
				onOpen: () => {
					attempt = 0;
					this.#opened(update);
				},
				onMessage: (data) => this.#received(data, update),
				onFailure: (failure) => {
					connection = null;
					if (failure.kind === "unauthorized") {
						this.#userId = null;
						this.#lastMessage = null;
						this.#failed(UNAUTHORIZED, update);
						return;
					}
					this.#failed(SSE_ERROR, update);
					reconnectTimer = setTimeout(() => {
						reconnectTimer = null;
						open();
					}, reconnectDelay(attempt++));
				},
			});
		};

		return {
			stream: {
				signIn: (userId: string) => {
					const live = connection !== null || reconnectTimer !== null;
					if (live && userId === currentUser) return;
					currentUser = userId;
					close();
					attempt = 0;
					this.#status = "connecting";
					this.#error = null;
					update();
					open();
				},
				signOut: () => {
					currentUser = null;
					close();
					this.#idle(update);
				},
			},
			stop: close,
		};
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
