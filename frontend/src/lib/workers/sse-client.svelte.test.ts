import { flushSync } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SSEStream } from "#lib/workers/sse-client.svelte.ts";
import type {
	SSEClientCommand,
	SSEWorkerMessage,
} from "#lib/workers/sse-worker.ts";

// Story 027-sse-session-lifecycle, criteria 2-4, client side (`SSEStream`).
//   criterion 2: the stream connects only once signed in; signOut() tells the worker to log out.
//   criterion 3: the no-SharedWorker fallback backs off 2s, 4s, ... and resets after a 200.
//   criterion 4: 401/403 stop the fallback retrying until the next signIn(); 503 backs off.
//   criterion 5 (client half): the tab answers the worker's pings with pongs.

const STREAM_URL = "/api/stream";
const TEN_MINUTES = 10 * 60_000;
const encoder = new TextEncoder();

// ---------------------------------------------------------------------------
// Fake SharedWorker, replacing the Vite `?sharedworker` constructor.
// ---------------------------------------------------------------------------

const fakeWorkers = vi.hoisted(() => {
	class FakeClientPort extends EventTarget {
		readonly posted: unknown[] = [];
		onmessage: ((e: MessageEvent) => void) | null = null;
		start = () => {};
		/** How many times the tab closed this port. */
		closeCalls = 0;
		close = () => {
			this.closeCalls++;
		};
		postMessage(msg: unknown) {
			this.posted.push(msg);
		}
		/** Delivers a worker -> client message to the tab. */
		emit(data: unknown) {
			const event = new MessageEvent("message", { data });
			this.onmessage?.(event);
			this.dispatchEvent(event);
		}
	}

	const instances: { port: FakeClientPort }[] = [];

	class FakeSharedWorker {
		readonly port = new FakeClientPort();
		constructor() {
			instances.push(this);
		}
	}

	return { instances, FakeSharedWorker };
});

vi.mock("#lib/workers/sse-worker.ts?sharedworker", () => ({
	default: fakeWorkers.FakeSharedWorker,
}));

function posted(): SSEClientCommand[] {
	return fakeWorkers.instances.flatMap(
		(w) => w.port.posted as SSEClientCommand[],
	);
}

function workerEmit(msg: SSEWorkerMessage) {
	for (const w of fakeWorkers.instances) w.port.emit(msg);
	flushSync();
}

// ---------------------------------------------------------------------------
// Fake fetch for the fallback path.
// ---------------------------------------------------------------------------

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
		this.promise.catch(() => {});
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

	push(text: string): void {
		if (this.#bodyClosed || !this.#body) return;
		this.#body.enqueue(encoder.encode(text));
	}

	end(): void {
		if (this.#bodyClosed || !this.#body) return;
		this.#bodyClosed = true;
		this.#body.close();
	}

	reject(error: unknown = new TypeError("Failed to fetch")): void {
		if (this.#settled) return;
		this.#settled = true;
		this.#reject(error);
	}
}

let connections: FakeConnection[] = [];
let fetchMock: ReturnType<typeof vi.fn>;

function stubFetch() {
	connections = [];
	fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
		const conn = new FakeConnection(String(input), init);
		connections.push(conn);
		return conn.promise;
	});
	vi.stubGlobal("fetch", fetchMock);
}

const fetchCount = () => fetchMock.mock.calls.length;
const lastConn = () => connections[connections.length - 1]!;

async function flush() {
	for (let i = 0; i < 10; i++) await vi.advanceTimersByTimeAsync(0);
	flushSync();
}

// ---------------------------------------------------------------------------

let cleanups: (() => void)[] = [];

/** Keeps the stream subscribed, like a component reading `.status`. */
function subscribe<T>(stream: SSEStream<T>) {
	const cleanup = $effect.root(() => {
		$effect(() => {
			void stream.status;
		});
	});
	cleanups.push(cleanup);
	flushSync();
	return cleanup;
}

beforeEach(() => {
	fakeWorkers.instances.length = 0;
	cleanups = [];
});

afterEach(() => {
	for (const c of cleanups) c();
	flushSync();
	vi.clearAllTimers();
	vi.useRealTimers();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

describe("SSEStream with the SharedWorker (criteria 2, 4, 5)", () => {
	it("criterion 2: subscribing without signing in sends no connect", () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);

		expect(posted().filter((m) => m.type === "connect")).toEqual([]);
	});

	it("criterion 2: signIn() after subscribing sends connect with the URL and user id", () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);

		stream.signIn("u1");
		flushSync();

		expect(posted()).toContainEqual({
			type: "connect",
			url: STREAM_URL,
			userId: "u1",
		});
	});

	it("criterion 2: signIn() before subscribing connects once the stream is subscribed", () => {
		const stream = new SSEStream({ url: STREAM_URL });
		stream.signIn("u1");
		flushSync();

		subscribe(stream);

		expect(posted()).toContainEqual({
			type: "connect",
			url: STREAM_URL,
			userId: "u1",
		});
	});

	it("criterion 2 (security): signing in as another user sends connect with the new user id", () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		flushSync();

		stream.signIn("u2");
		flushSync();

		const connects = posted().filter((m) => m.type === "connect");
		expect(connects.at(-1)).toEqual({
			type: "connect",
			url: STREAM_URL,
			userId: "u2",
		});
	});

	it("criterion 2: signOut() posts logout to the worker", () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		flushSync();

		stream.signOut();
		flushSync();

		expect(posted()).toContainEqual({ type: "logout" });
	});

	it("criterion 2: signOut() with no active subscriber still posts logout to the shared worker", () => {
		const stream = new SSEStream({ url: STREAM_URL });

		stream.signOut();

		expect(fakeWorkers.instances).toHaveLength(1);
		const port = fakeWorkers.instances[0]!.port;
		expect(port.posted).toEqual([{ type: "logout" }, { type: "unload" }]);
	});

	it("criterion 2: signOut() after the last subscriber is gone still posts logout", () => {
		const stream = new SSEStream({ url: STREAM_URL });
		const cleanup = subscribe(stream);
		stream.signIn("u1");
		flushSync();
		cleanup();
		flushSync();
		const before = fakeWorkers.instances.length;

		stream.signOut();

		expect(fakeWorkers.instances).toHaveLength(before + 1);
		expect(fakeWorkers.instances.at(-1)!.port.posted).toEqual([
			{ type: "logout" },
			{ type: "unload" },
		]);
	});

	it("criterion 2: a closed/logout message from the worker sets status to idle", () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		flushSync();
		workerEmit({ type: "open" });
		expect(stream.status).toBe("open");

		workerEmit({ type: "closed", reason: "logout" });

		expect(stream.status).toBe("idle");
	});

	it("criterion 4: a closed/unauthorized message sets status error with error 'unauthorized'", () => {
		const onError = vi.fn();
		const stream = new SSEStream({ url: STREAM_URL, onError });
		subscribe(stream);
		stream.signIn("u1");
		flushSync();

		workerEmit({ type: "closed", reason: "unauthorized" });

		expect(stream.status).toBe("error");
		expect(stream.error).toBe("unauthorized");
	});

	it("criterion 5: the tab answers each worker ping with a pong", () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		flushSync();
		expect(fakeWorkers.instances.length).toBeGreaterThan(0);

		workerEmit({ type: "ping" });
		workerEmit({ type: "ping" });

		expect(posted().filter((m) => m.type === "pong")).toHaveLength(2);
	});

	it("criterion 2: messages from the worker still reach onMessage after signIn", () => {
		const onMessage = vi.fn();
		const stream = new SSEStream({ url: STREAM_URL, onMessage });
		subscribe(stream);
		stream.signIn("u1");
		flushSync();

		workerEmit({ type: "message", data: "hello" });

		expect(onMessage).toHaveBeenCalledWith("hello");
	});
});

describe("SSEStream fallback without SharedWorker (criteria 2, 3, 4)", () => {
	beforeEach(() => {
		vi.useFakeTimers();
		vi.stubGlobal("SharedWorker", undefined);
		vi.spyOn(Math, "random").mockReturnValue(1);
		stubFetch();
	});

	it("criterion 2: no fetch happens before signIn()", async () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		await flush();
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);

		expect(fetchCount()).toBe(0);
		expect(fakeWorkers.instances).toHaveLength(0);
	});

	it("criterion 2: signIn() opens one fetch to the stream URL", async () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);

		stream.signIn("u1");
		await flush();

		expect(fetchCount()).toBe(1);
		expect(lastConn().url).toBe(STREAM_URL);
	});

	it("criterion 2: calling signIn() twice with the same user opens only one fetch", async () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);

		stream.signIn("u1");
		await flush();
		stream.signIn("u1");
		await flush();
		expect(fetchCount()).toBe(1);

		lastConn().respond(200);
		await flush();
		const conn = lastConn();
		stream.signIn("u1");
		await flush();

		expect(fetchCount()).toBe(1);
		expect(conn.aborted).toBe(false);
	});

	it("criterion 3: a 200 sets status open and parsed messages reach onMessage", async () => {
		const onMessage = vi.fn();
		const onOpen = vi.fn();
		const stream = new SSEStream({ url: STREAM_URL, onMessage, onOpen });
		subscribe(stream);
		stream.signIn("u1");
		await flush();

		lastConn().respond(200);
		await flush();
		lastConn().push("data: hi\n\n");
		await flush();

		expect(onOpen).toHaveBeenCalledTimes(1);
		expect(stream.status).toBe("open");
		expect(onMessage).toHaveBeenCalledWith("hi");
	});

	it("criterion 3, 4: 503s back off 2s then 4s, and a 200 resets the delay to 2s", async () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		await flush();

		lastConn().respond(503);
		await flush();
		expect(stream.status).toBe("error");
		await vi.advanceTimersByTimeAsync(1999);
		expect(fetchCount()).toBe(1);
		await vi.advanceTimersByTimeAsync(1);
		expect(fetchCount()).toBe(2);

		lastConn().respond(503);
		await flush();
		await vi.advanceTimersByTimeAsync(3999);
		expect(fetchCount()).toBe(2);
		await vi.advanceTimersByTimeAsync(1);
		expect(fetchCount()).toBe(3);

		lastConn().respond(200);
		await flush();
		lastConn().end();
		await flush();
		await vi.advanceTimersByTimeAsync(1999);
		expect(fetchCount()).toBe(3);
		await vi.advanceTimersByTimeAsync(1);
		expect(fetchCount()).toBe(4);
	});

	it("criterion 3: the delay caps at 60 seconds", async () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		await flush();

		for (const delay of [2000, 4000, 8000, 16_000, 32_000]) {
			lastConn().respond(503);
			await flush();
			await vi.advanceTimersByTimeAsync(delay);
		}
		expect(fetchCount()).toBe(6);

		for (let i = 0; i < 2; i++) {
			const before = fetchCount();
			lastConn().respond(503);
			await flush();
			await vi.advanceTimersByTimeAsync(59_999);
			expect(fetchCount()).toBe(before);
			await vi.advanceTimersByTimeAsync(1);
			expect(fetchCount()).toBe(before + 1);
		}
	});

	it.each([401, 403])(
		"criterion 4: a %i stops retrying until signIn() is called again",
		async (status) => {
			const stream = new SSEStream({ url: STREAM_URL });
			subscribe(stream);
			stream.signIn("u1");
			await flush();

			lastConn().respond(status);
			await flush();
			await vi.advanceTimersByTimeAsync(TEN_MINUTES);
			expect(fetchCount()).toBe(1);

			stream.signIn("u1");
			await flush();
			expect(fetchCount()).toBe(2);
		},
	);

	it("criterion 2: signOut() aborts the open connection and nothing reconnects", async () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		await flush();
		lastConn().respond(200);
		await flush();
		const conn = lastConn();

		stream.signOut();
		await flush();
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);

		expect(conn.aborted).toBe(true);
		expect(fetchCount()).toBe(1);
	});

	it("criterion 2: signOut() during a pending reconnect cancels it", async () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		await flush();
		lastConn().respond(503);
		await flush();

		stream.signOut();
		await flush();
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);

		expect(fetchCount()).toBe(1);
	});

	it("criterion 2: signing in again after signOut() opens exactly one new connection", async () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		await flush();
		stream.signOut();
		await flush();

		stream.signIn("u2");
		await flush();

		expect(fetchCount()).toBe(2);
	});

	it("criterion 3: unsubscribing aborts the connection and stops reconnects", async () => {
		const stream = new SSEStream({ url: STREAM_URL });
		const cleanup = subscribe(stream);
		stream.signIn("u1");
		await flush();
		lastConn().respond(200);
		await flush();
		const conn = lastConn();

		cleanup();
		flushSync();
		await flush();
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);

		expect(conn.aborted).toBe(true);
		expect(fetchCount()).toBe(1);
	});
});

// ---------------------------------------------------------------------------
// Story 027 review fixes (client side).
// ---------------------------------------------------------------------------

const lastPort = () => fakeWorkers.instances.at(-1)!.port;
const connectsOn = (port: { posted: unknown[] }) =>
	(port.posted as SSEClientCommand[]).filter((m) => m.type === "connect");

describe("SSEStream worker path: no reconnect without a new signIn (criteria 2, 4, security)", () => {
	it.each(["logout", "unauthorized"] as const)(
		"criteria 2, 4 (security): after closed/%s, re-subscribing without signIn sends no connect on the new port",
		(reason) => {
			const stream = new SSEStream({ url: STREAM_URL });
			const cleanup = subscribe(stream);
			stream.signIn("u1");
			flushSync();
			workerEmit({ type: "open" });

			workerEmit({ type: "closed", reason });
			cleanup();
			flushSync();
			const before = fakeWorkers.instances.length;
			subscribe(stream);

			expect(fakeWorkers.instances.length).toBe(before + 1);
			expect(connectsOn(lastPort())).toEqual([]);
		},
	);

	it.each(["logout", "unauthorized"] as const)(
		"criteria 2, 4: after closed/%s, signIn() connects again",
		(reason) => {
			const stream = new SSEStream({ url: STREAM_URL });
			const cleanup = subscribe(stream);
			stream.signIn("u1");
			flushSync();
			workerEmit({ type: "closed", reason });
			cleanup();
			flushSync();
			subscribe(stream);

			stream.signIn("u1");
			flushSync();

			expect(connectsOn(lastPort())).toEqual([
				{ type: "connect", url: STREAM_URL, userId: "u1" },
			]);
		},
	);
});

describe("SSEStream lastMessage is cleared across sessions (criterion 2, security)", () => {
	function withMessage() {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		flushSync();
		workerEmit({ type: "open" });
		workerEmit({ type: "message", data: "secret-u1" });
		expect(stream.lastMessage).toBe("secret-u1");
		return stream;
	}

	it("criterion 2 (security): lastMessage is null after signOut()", () => {
		const stream = withMessage();

		stream.signOut();
		flushSync();

		expect(stream.lastMessage).toBeNull();
	});

	it("criterion 2 (security): lastMessage is null after closed/logout from the worker", () => {
		const stream = withMessage();

		workerEmit({ type: "closed", reason: "logout" });

		expect(stream.lastMessage).toBeNull();
	});

	it("criterion 2 (security): lastMessage is null after signIn() with a different user", () => {
		const stream = withMessage();

		stream.signIn("u2");
		flushSync();

		expect(stream.lastMessage).toBeNull();
	});

	it("criterion 2: signIn() with the same user keeps lastMessage", () => {
		const stream = withMessage();

		stream.signIn("u1");
		flushSync();

		expect(stream.lastMessage).toBe("secret-u1");
	});
});

describe("SSEStream worker path status on user switch (criterion 2)", () => {
	it("criterion 2: when open, signIn() with a different user sets status to connecting", () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		flushSync();
		workerEmit({ type: "open" });
		expect(stream.status).toBe("open");

		stream.signIn("u2");
		flushSync();

		expect(stream.status).toBe("connecting");
	});

	it("criterion 2: when open, signIn() with the same user leaves status open", () => {
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		flushSync();
		workerEmit({ type: "open" });

		stream.signIn("u1");
		flushSync();

		expect(stream.status).toBe("open");
	});
});

describe("SSEStream signOut() without a subscriber (criterion 2)", () => {
	it("criterion 2: posts logout and unload and does not close the port (the worker removes it on unload)", () => {
		const stream = new SSEStream({ url: STREAM_URL });

		stream.signOut();

		expect(fakeWorkers.instances).toHaveLength(1);
		const port = lastPort();
		expect(port.posted).toEqual([{ type: "logout" }, { type: "unload" }]);
		expect(port.closeCalls).toBe(0);
	});
});

describe("SSEStream fallback: review fixes (criteria 3, 4)", () => {
	beforeEach(() => {
		vi.useFakeTimers();
		vi.stubGlobal("SharedWorker", undefined);
		vi.spyOn(Math, "random").mockReturnValue(1);
		stubFetch();
	});

	it.each([401, 403])(
		"criterion 4 (security): after a %i, re-subscribing without signIn opens no new fetch",
		async (status) => {
			const stream = new SSEStream({ url: STREAM_URL });
			const cleanup = subscribe(stream);
			stream.signIn("u1");
			await flush();
			lastConn().respond(status);
			await flush();

			cleanup();
			flushSync();
			subscribe(stream);
			await flush();
			await vi.advanceTimersByTimeAsync(TEN_MINUTES);

			expect(fetchCount()).toBe(1);
		},
	);

	it("criterion 3: a rejected fetch reconnects with backoff (random 0: at 1000ms, not at 999ms)", async () => {
		vi.mocked(Math.random).mockReturnValue(0);
		const stream = new SSEStream({ url: STREAM_URL });
		subscribe(stream);
		stream.signIn("u1");
		await flush();

		lastConn().reject();
		await flush();
		expect(stream.status).toBe("error");

		await vi.advanceTimersByTimeAsync(999);
		expect(fetchCount()).toBe(1);
		await vi.advanceTimersByTimeAsync(1);
		expect(fetchCount()).toBe(2);
	});
});
