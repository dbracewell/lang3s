/// <reference lib="webworker" />

export type SSEWorkerMessage<T = string> =
	| { type: "open" }
	| { type: "message"; data: T }
	| { type: "error"; data: string };

export type SSEClientCommand =
	{ type: "connect"; url?: string } | { type: "unload" };

const workerScope = self as unknown as SharedWorkerGlobalScope;

const ports = new Set<MessagePort>();
let eventSource: EventSource | null = null;
let currentUrl = "/api/stream";
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

function clearReconnectTimer() {
	if (reconnectTimer !== null) {
		clearTimeout(reconnectTimer);
		reconnectTimer = null;
	}
}

function closeSSE() {
	clearReconnectTimer();
	if (eventSource) {
		eventSource.close();
		eventSource = null;
	}
}

function initSSE(url = currentUrl) {
	if (ports.size === 0) return;

	if (eventSource && currentUrl === url) {
		return;
	}

	closeSSE();
	currentUrl = url;

	eventSource = new EventSource(currentUrl);

	eventSource.onopen = () => {
		broadcast({ type: "open" });
	};

	eventSource.onmessage = (event: MessageEvent<string>) => {
		broadcast({ type: "message", data: event.data });
	};

	eventSource.onerror = () => {
		broadcast({ type: "error", data: "SSE error" });
		closeSSE();

		if (ports.size > 0) {
			reconnectTimer = setTimeout(() => {
				reconnectTimer = null;
				initSSE(currentUrl);
			}, 2000);
		}
	};
}

function broadcast(payload: SSEWorkerMessage) {
	for (const port of ports) {
		try {
			port.postMessage(payload);
		} catch {
			ports.delete(port);
		}
	}
}

workerScope.onconnect = (event: MessageEvent) => {
	const port = event.ports[0];
	if (!port) return;

	ports.add(port);
	port.start();

	port.onmessage = (e: MessageEvent<SSEClientCommand | "unload">) => {
		const msg = e.data;
		if (
			msg === "unload" ||
			(typeof msg === "object" && msg?.type === "unload")
		) {
			ports.delete(port);
			if (ports.size === 0) {
				closeSSE();
			}
		} else if (typeof msg === "object" && msg?.type === "connect") {
			initSSE(msg.url ?? currentUrl);
		}
	};

	initSSE(currentUrl);
};
