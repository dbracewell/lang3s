import { afterEach, describe, expect, it, vi } from "vitest";
import {
	openSseConnection,
	type SseConnectionHandlers,
} from "#lib/workers/sse-connection.ts";

// Story 027-sse-session-lifecycle, criteria 3 and 4: the SSE stream is read over fetch so the
// HTTP status is visible. 401/403 are reported as "unauthorized" (stop retrying), everything
// else (503, network errors, stream end) as "retry" (back off and reconnect).

const URL_ = "/api/stream";
const encoder = new TextEncoder();

/** One fetch call, with its response and body under the test's control. */
class FakeConnection {
	readonly url: string;
	readonly init: RequestInit | undefined;
	readonly promise: Promise<Response>;
	#resolve!: (r: Response) => void;
	#reject!: (e: unknown) => void;
	#body: ReadableStreamDefaultController<Uint8Array> | null = null;
	#settled = false;
	#bodyClosed = false;

	constructor(url: string, init: RequestInit | undefined) {
		this.url = url;
		this.init = init;
		this.promise = new Promise<Response>((resolve, reject) => {
			this.#resolve = resolve;
			this.#reject = reject;
		});
		init?.signal?.addEventListener("abort", () => {
			const err = new DOMException("aborted", "AbortError");
			if (!this.#settled) {
				this.#settled = true;
				this.#reject(err);
			}
			if (this.#body && !this.#bodyClosed) {
				this.#bodyClosed = true;
				this.#body.error(err);
			}
		});
	}

	get aborted(): boolean {
		return this.init?.signal?.aborted ?? false;
	}

	respond(status: number): void {
		if (this.#settled) return;
		this.#settled = true;
		if (status !== 200) {
			this.#resolve(new Response("nope", { status }));
			return;
		}
		const body = new ReadableStream<Uint8Array>({
			start: (controller) => {
				this.#body = controller;
			},
		});
		this.#resolve(
			new Response(body, {
				status: 200,
				headers: { "Content-Type": "text/event-stream" },
			}),
		);
	}

	reject(error: unknown = new TypeError("Failed to fetch")): void {
		if (this.#settled) return;
		this.#settled = true;
		this.#reject(error);
	}

	push(text: string): void {
		this.pushBytes(encoder.encode(text));
	}

	pushBytes(bytes: Uint8Array): void {
		if (this.#bodyClosed) return;
		this.#body!.enqueue(bytes);
	}

	end(): void {
		if (this.#bodyClosed) return;
		this.#bodyClosed = true;
		this.#body!.close();
	}

	fail(error: unknown = new TypeError("network error")): void {
		if (this.#bodyClosed) return;
		this.#bodyClosed = true;
		this.#body!.error(error);
	}
}

function fakeFetch() {
	const connections: FakeConnection[] = [];
	const fetchImpl = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
		const conn = new FakeConnection(String(input), init);
		connections.push(conn);
		return conn.promise;
	});
	return {
		fetchImpl: fetchImpl as unknown as typeof fetch,
		mock: fetchImpl,
		connections,
	};
}

function handlers() {
	return {
		onOpen: vi.fn<SseConnectionHandlers["onOpen"]>(),
		onMessage: vi.fn<SseConnectionHandlers["onMessage"]>(),
		onFailure: vi.fn<SseConnectionHandlers["onFailure"]>(),
	};
}

/** Lets pending fetch/stream promise chains run. */
async function flush(rounds = 20) {
	for (let i = 0; i < rounds; i++) {
		await new Promise<void>((resolve) => setTimeout(resolve, 0));
	}
}

async function opened() {
	const f = fakeFetch();
	const h = handlers();
	const connection = openSseConnection(URL_, h, f.fetchImpl);
	const conn = f.connections[0]!;
	conn.respond(200);
	await flush();
	return { ...f, h, conn, connection };
}

afterEach(() => {
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

describe("openSseConnection request (criteria 3, 4)", () => {
	it("criteria 3, 4: fetches the URL once with an event-stream Accept header, same-origin credentials, and an abort signal", () => {
		const f = fakeFetch();
		openSseConnection(URL_, handlers(), f.fetchImpl);

		expect(f.mock).toHaveBeenCalledTimes(1);
		const [url, init] = f.mock.mock.calls[0]!;
		expect(String(url)).toBe(URL_);
		expect(new Headers(init?.headers).get("Accept")).toBe(
			"text/event-stream",
		);
		expect(init?.credentials).toBe("same-origin");
		expect(init?.signal).toBeInstanceOf(AbortSignal);
		expect(init?.signal?.aborted).toBe(false);
	});

	it("criteria 3, 4: defaults to the global fetch", () => {
		const f = fakeFetch();
		vi.stubGlobal("fetch", f.fetchImpl);

		openSseConnection(URL_, handlers());

		expect(f.mock).toHaveBeenCalledTimes(1);
		expect(String(f.mock.mock.calls[0]![0])).toBe(URL_);
	});
});

describe("openSseConnection 200 and event parsing (criterion 3)", () => {
	it("criterion 3: a 200 response calls onOpen once and reports no failure", async () => {
		const { h } = await opened();

		expect(h.onOpen).toHaveBeenCalledTimes(1);
		expect(h.onFailure).not.toHaveBeenCalled();
		expect(h.onMessage).not.toHaveBeenCalled();
	});

	it("criterion 3: onOpen is not called before the response arrives", async () => {
		const f = fakeFetch();
		const h = handlers();
		openSseConnection(URL_, h, f.fetchImpl);
		await flush();

		expect(h.onOpen).not.toHaveBeenCalled();
	});

	it("criterion 3: a single data event is delivered without the 'data: ' prefix", async () => {
		const { h, conn } = await opened();

		conn.push('data: {"type":"x"}\n\n');
		await flush();

		expect(h.onMessage).toHaveBeenCalledTimes(1);
		expect(h.onMessage).toHaveBeenCalledWith('{"type":"x"}');
	});

	it("criterion 3: onOpen fires before the first message", async () => {
		const { h, conn } = await opened();
		conn.push("data: first\n\n");
		await flush();

		expect(h.onOpen.mock.invocationCallOrder[0]!).toBeLessThan(
			h.onMessage.mock.invocationCallOrder[0]!,
		);
	});

	it("criterion 3: multiple data lines in one event are joined with a newline", async () => {
		const { h, conn } = await opened();

		conn.push("data: line one\ndata: line two\ndata: three\n\n");
		await flush();

		expect(h.onMessage).toHaveBeenCalledTimes(1);
		expect(h.onMessage).toHaveBeenCalledWith("line one\nline two\nthree");
	});

	it("criterion 3: only one optional space after 'data:' is stripped", async () => {
		const { h, conn } = await opened();

		conn.push("data:nospace\n\n");
		conn.push("data:  two spaces\n\n");
		await flush();

		expect(h.onMessage.mock.calls).toEqual([["nospace"], [" two spaces"]]);
	});

	it("criterion 3: heartbeat comment events (':\\n\\n') are ignored", async () => {
		const { h, conn } = await opened();

		conn.push(":\n\n");
		conn.push(":\n\n");
		await flush();

		expect(h.onMessage).not.toHaveBeenCalled();
		expect(h.onFailure).not.toHaveBeenCalled();
	});

	it("criterion 3: comment lines inside an event are skipped", async () => {
		const { h, conn } = await opened();

		conn.push(": keep-alive\ndata: payload\n\n");
		await flush();

		expect(h.onMessage).toHaveBeenCalledTimes(1);
		expect(h.onMessage).toHaveBeenCalledWith("payload");
	});

	it("criterion 3: several events in one chunk are each delivered, in order", async () => {
		const { h, conn } = await opened();

		conn.push("data: a\n\n:\n\ndata: b\n\ndata: c\n\n");
		await flush();

		expect(h.onMessage.mock.calls).toEqual([["a"], ["b"], ["c"]]);
	});

	it("criterion 3: an event split across chunks is delivered once, when complete", async () => {
		const { h, conn } = await opened();

		conn.push("da");
		await flush();
		conn.push('ta: {"a"');
		await flush();
		conn.push(":1}\n");
		await flush();
		expect(h.onMessage).not.toHaveBeenCalled();

		conn.push("\n");
		await flush();

		expect(h.onMessage).toHaveBeenCalledTimes(1);
		expect(h.onMessage).toHaveBeenCalledWith('{"a":1}');
	});

	it("criterion 3: the blank-line separator split across chunks still ends the event", async () => {
		const { h, conn } = await opened();

		conn.push("data: one\n");
		await flush();
		conn.push("\ndata: two\n\n");
		await flush();

		expect(h.onMessage.mock.calls).toEqual([["one"], ["two"]]);
	});

	it("criterion 3: a multi-byte UTF-8 character split across chunks is decoded intact", async () => {
		const { h, conn } = await opened();
		const bytes = encoder.encode("data: café\n\n");
		const cut = bytes.indexOf(0xc3) + 1;

		conn.pushBytes(bytes.slice(0, cut));
		await flush();
		conn.pushBytes(bytes.slice(cut));
		await flush();

		expect(h.onMessage).toHaveBeenCalledWith("café");
	});
});

describe("openSseConnection failures (criteria 3, 4)", () => {
	it.each([401, 403] as const)(
		"criterion 4: a %i response reports an unauthorized failure and never opens",
		async (status) => {
			const f = fakeFetch();
			const h = handlers();
			openSseConnection(URL_, h, f.fetchImpl);

			f.connections[0]!.respond(status);
			await flush();

			expect(h.onFailure).toHaveBeenCalledTimes(1);
			expect(h.onFailure).toHaveBeenCalledWith({
				kind: "unauthorized",
				status,
			});
			expect(h.onOpen).not.toHaveBeenCalled();
			expect(h.onMessage).not.toHaveBeenCalled();
		},
	);

	it.each([503, 500, 502, 429, 404])(
		"criteria 3, 4: a %i response reports a retry failure with its status",
		async (status) => {
			const f = fakeFetch();
			const h = handlers();
			openSseConnection(URL_, h, f.fetchImpl);

			f.connections[0]!.respond(status);
			await flush();

			expect(h.onFailure).toHaveBeenCalledTimes(1);
			expect(h.onFailure).toHaveBeenCalledWith({ kind: "retry", status });
			expect(h.onOpen).not.toHaveBeenCalled();
		},
	);

	it("criterion 3: a rejected fetch (network error) reports a retry failure without a status", async () => {
		const f = fakeFetch();
		const h = handlers();
		openSseConnection(URL_, h, f.fetchImpl);

		f.connections[0]!.reject();
		await flush();

		expect(h.onFailure).toHaveBeenCalledTimes(1);
		const failure = h.onFailure.mock.calls[0]![0];
		expect(failure.kind).toBe("retry");
		expect(
			"status" in failure ? failure.status : undefined,
		).toBeUndefined();
		expect(h.onOpen).not.toHaveBeenCalled();
	});

	it("criterion 3: the body ending after a 200 reports exactly one retry failure", async () => {
		const { h, conn } = await opened();
		conn.push("data: last\n\n");
		await flush();

		conn.end();
		await flush();

		expect(h.onMessage).toHaveBeenCalledWith("last");
		expect(h.onFailure).toHaveBeenCalledTimes(1);
		expect(h.onFailure.mock.calls[0]![0].kind).toBe("retry");
	});

	it("criterion 3: the body erroring after a 200 reports exactly one retry failure", async () => {
		const { h, conn } = await opened();

		conn.fail();
		await flush();

		expect(h.onFailure).toHaveBeenCalledTimes(1);
		expect(h.onFailure.mock.calls[0]![0].kind).toBe("retry");
	});
});

describe("openSseConnection close() (criteria 3, 4)", () => {
	it("criteria 3, 4: close() before the response aborts the fetch signal and fires no handler", async () => {
		const f = fakeFetch();
		const h = handlers();
		const connection = openSseConnection(URL_, h, f.fetchImpl);
		const conn = f.connections[0]!;

		connection.close();
		await flush();
		conn.respond(200);
		await flush();

		expect(conn.aborted).toBe(true);
		expect(h.onOpen).not.toHaveBeenCalled();
		expect(h.onMessage).not.toHaveBeenCalled();
		expect(h.onFailure).not.toHaveBeenCalled();
	});

	it("criteria 3, 4: close() after open aborts the signal; later data, end, or abort errors fire no handler", async () => {
		const { h, conn, connection } = await opened();
		conn.push("data: before\n\n");
		await flush();
		expect(h.onMessage).toHaveBeenCalledTimes(1);

		connection.close();
		await flush();
		conn.push("data: after\n\n");
		conn.end();
		await flush();

		expect(conn.aborted).toBe(true);
		expect(h.onMessage).toHaveBeenCalledTimes(1);
		expect(h.onFailure).not.toHaveBeenCalled();
	});

	it("criteria 3, 4: close() is idempotent", async () => {
		const { h, connection } = await opened();

		connection.close();
		expect(() => connection.close()).not.toThrow();
		await flush();

		expect(h.onFailure).not.toHaveBeenCalled();
	});

	it("criteria 3, 4: close() after a failure does not report anything further", async () => {
		const f = fakeFetch();
		const h = handlers();
		const connection = openSseConnection(URL_, h, f.fetchImpl);
		f.connections[0]!.respond(503);
		await flush();

		connection.close();
		await flush();

		expect(h.onFailure).toHaveBeenCalledTimes(1);
	});
});

// Story 027 review fixes: a 200 without a body, and releasing the body of non-200 responses.
describe("openSseConnection response bodies (criteria 3, 4)", () => {
	it("criterion 3: a 200 with body null reports exactly one retry failure and never opens", async () => {
		const h = handlers();
		const fetchImpl = vi.fn(
			async () => new Response(null, { status: 200 }),
		);

		openSseConnection(URL_, h, fetchImpl as unknown as typeof fetch);
		await flush();

		expect(h.onFailure).toHaveBeenCalledTimes(1);
		expect(h.onFailure.mock.calls[0]![0].kind).toBe("retry");
		expect(h.onOpen).not.toHaveBeenCalled();
		expect(h.onMessage).not.toHaveBeenCalled();
	});

	it.each([503, 500, 429, 401, 403])(
		"criteria 3, 4: a %i response with a body cancels that body",
		async (status) => {
			const cancel = vi.fn();
			const body = new ReadableStream<Uint8Array>({
				start(controller) {
					controller.enqueue(encoder.encode("busy"));
				},
				cancel,
			});
			const h = handlers();
			const fetchImpl = vi.fn(async () => new Response(body, { status }));

			openSseConnection(URL_, h, fetchImpl as unknown as typeof fetch);
			await flush();

			expect(h.onFailure).toHaveBeenCalledTimes(1);
			expect(cancel).toHaveBeenCalledTimes(1);
		},
	);
});
