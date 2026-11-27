/// <reference lib="webworker" />

import { reconnectDelay } from "#lib/workers/backoff.ts";
import {
	openSseConnection,
	type SseConnection,
	type SseFailure,
} from "#lib/workers/sse-connection.ts";

export type SSEWorkerMessage<T = string> =
	| { type: "open" }
	| { type: "message"; data: T }
	| { type: "error"; data: string }
	| { type: "ping" }
	| { type: "closed"; reason: "logout" | "unauthorized" };

export type SSEClientCommand =
	| { type: "connect"; userId: string; url?: string }
	| { type: "logout" }
	| { type: "pong" }
	| { type: "unload" };

/** How often every port is pinged. */
export const PING_INTERVAL_MS = 30_000;

/** A port that misses this many pings in a row is removed at the next ping tick. */
export const MAX_MISSED_PINGS = 2;

const DEFAULT_URL = "/api/stream";

export interface SseHubOptions {
	fetch?: typeof fetch;
	random?: () => number;
}

interface PortState {
	/** The user this tab signed in as, or null until it sends `connect`. */
	userId: string | null;
	missedPings: number;
}

/**
 * The shared SSE hub behind the SharedWorker. One stream serves every tab; events go only
 * to ports tagged with the stream's user. Logout and 401/403 stop the stream until a tab
 * sends a new `connect`; other failures reconnect with backoff.
 */
export function createSseHub({
	fetch: fetchImpl = fetch,
	random = Math.random,
}: SseHubOptions = {}) {
	const ports = new Map<MessagePort, PortState>();
	/** The stream the hub wants open, or null after logout, 401/403, or with no ports. */
	let target: { userId: string; url: string } | null = null;
	let currentUrl = DEFAULT_URL;
	let connection: SseConnection | null = null;
	let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
	let pingTimer: ReturnType<typeof setInterval> | null = null;
	let attempt = 0;
	let streamOpen = false;

	const post = (port: MessagePort, msg: SSEWorkerMessage) => {
		try {
			port.postMessage(msg);
		} catch {
			removePort(port);
		}
	};

	const broadcast = (msg: SSEWorkerMessage) => {
		for (const port of [...ports.keys()]) post(port, msg);
	};

	const sendToUser = (userId: string, msg: SSEWorkerMessage) => {
		for (const [port, state] of [...ports]) {
			if (state.userId === userId) post(port, msg);
		}
	};

	const closeStream = () => {
		if (reconnectTimer !== null) {
			clearTimeout(reconnectTimer);
			reconnectTimer = null;
		}
		connection?.close();
		connection = null;
		streamOpen = false;
	};

	const stop = () => {
		closeStream();
		target = null;
		attempt = 0;
	};

	const open = () => {
		const stream = target;
		if (!stream) return;
		connection = openSseConnection(
			stream.url,
			{
				onOpen: () => {
					attempt = 0;
					streamOpen = true;
					sendToUser(stream.userId, { type: "open" });
				},
				onMessage: (data) => {
					sendToUser(stream.userId, { type: "message", data });
				},
				onFailure: (failure: SseFailure) => {
					connection = null;
					streamOpen = false;
					if (failure.kind === "unauthorized") {
						stop();
						sendToUser(stream.userId, {
							type: "closed",
							reason: "unauthorized",
						});
						for (const state of ports.values()) {
							if (state.userId === stream.userId)
								state.userId = null;
						}
						return;
					}
					sendToUser(stream.userId, {
						type: "error",
						data: "SSE error",
					});
					reconnectTimer = setTimeout(
						() => {
							reconnectTimer = null;
							open();
						},
						reconnectDelay(attempt++, random),
					);
				},
			},
			fetchImpl,
		);
	};

	const connect = (port: MessagePort, userId: string, url: string) => {
		currentUrl = url;
		if (target?.userId === userId && target.url === url) {
			// A tab joining an already open stream still needs to learn it is open.
			if (streamOpen) post(port, { type: "open" });
			return;
		}
		stop();
		target = { userId, url };
		open();
	};

	const logout = () => {
		stop();
		for (const state of ports.values()) state.userId = null;
		broadcast({ type: "closed", reason: "logout" });
	};

	const pingAll = () => {
		for (const [port, state] of [...ports]) {
			if (state.missedPings >= MAX_MISSED_PINGS) {
				removePort(port);
				continue;
			}
			state.missedPings++;
			post(port, { type: "ping" });
		}
	};

	function removePort(port: MessagePort) {
		if (!ports.delete(port)) return;
		if (ports.size > 0) return;
		stop();
		if (pingTimer !== null) {
			clearInterval(pingTimer);
			pingTimer = null;
		}
	}

	const handleCommand = (
		port: MessagePort,
		msg: SSEClientCommand | "unload",
	) => {
		const state = ports.get(port);
		if (!state) return;
		state.missedPings = 0;
		if (msg === "unload" || msg?.type === "unload") {
			removePort(port);
		} else if (msg?.type === "connect") {
			state.userId = msg.userId;
			connect(port, msg.userId, msg.url ?? currentUrl);
		} else if (msg?.type === "logout") {
			logout();
		}
	};

	return {
		addPort(port: MessagePort) {
			ports.set(port, { userId: null, missedPings: 0 });
			port.addEventListener(
				"message",
				(e: MessageEvent<SSEClientCommand | "unload">) =>
					handleCommand(port, e.data),
			);
			port.start();
			pingTimer ??= setInterval(pingAll, PING_INTERVAL_MS);
		},
	};
}

// Only wire the worker entry point inside a SharedWorker, so the module can be imported
// (and tested) elsewhere.
if (
	typeof SharedWorkerGlobalScope !== "undefined" &&
	self instanceof SharedWorkerGlobalScope
) {
	const hub = createSseHub();
	self.onconnect = (event: MessageEvent) => {
		const port = event.ports[0];
		if (port) hub.addPort(port);
	};
}
