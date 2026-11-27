/**
 * Why an SSE connection ended. `unauthorized` (401/403) means the caller must sign in again
 * before reconnecting; `retry` (any other status, network errors, or the stream ending)
 * means reconnect with backoff.
 */
export type SseFailure =
	| { kind: "unauthorized"; status: 401 | 403 }
	| { kind: "retry"; status?: number };

export interface SseConnectionHandlers {
	/** The server answered 200 and the event stream is open. */
	onOpen: () => void;
	/** One complete event's `data` (multiple `data:` lines joined by "\n"). */
	onMessage: (data: string) => void;
	/** The connection ended. Called at most once, and never after `close()`. */
	onFailure: (failure: SseFailure) => void;
}

export interface SseConnection {
	/** Aborts the request. No handler runs afterwards. Safe to call more than once. */
	close: () => void;
}

/** Returns the `data` of one raw event block, or `null` when it has no data lines. */
function eventData(block: string): string | null {
	const data: string[] = [];
	for (const line of block.split("\n")) {
		if (!line.startsWith("data:")) continue;
		const value = line.slice(5);
		data.push(value.startsWith(" ") ? value.slice(1) : value);
	}
	return data.length > 0 ? data.join("\n") : null;
}

/**
 * Opens an SSE stream over `fetch` so the HTTP status is visible (EventSource hides it).
 * Events are separated by a blank line; comment lines (`:`) and other fields are ignored.
 */
export function openSseConnection(
	url: string,
	handlers: SseConnectionHandlers,
	fetchImpl: typeof fetch = fetch,
): SseConnection {
	const controller = new AbortController();
	let done = false;

	const fail = (failure: SseFailure) => {
		if (done) return;
		done = true;
		handlers.onFailure(failure);
	};

	const read = async () => {
		const response = await fetchImpl(url, {
			headers: { Accept: "text/event-stream" },
			credentials: "same-origin",
			signal: controller.signal,
		});
		if (done) return;
		if (response.status !== 200) {
			void response.body?.cancel().catch(() => {});
		}
		if (response.status === 401 || response.status === 403) {
			fail({ kind: "unauthorized", status: response.status });
			return;
		}
		if (response.status !== 200 || !response.body) {
			fail({ kind: "retry", status: response.status });
			return;
		}
		handlers.onOpen();

		const reader = response.body
			.pipeThrough(new TextDecoderStream())
			.getReader();
		let buffer = "";
		for (;;) {
			const { value, done: ended } = await reader.read();
			if (done) return;
			if (ended) break;
			buffer += value;
			let end = buffer.indexOf("\n\n");
			while (end !== -1) {
				const data = eventData(buffer.slice(0, end));
				buffer = buffer.slice(end + 2);
				if (data !== null) handlers.onMessage(data);
				if (done) return;
				end = buffer.indexOf("\n\n");
			}
		}
		fail({ kind: "retry" });
	};

	read().catch(() => fail({ kind: "retry" }));

	return {
		close() {
			done = true;
			controller.abort();
		},
	};
}
