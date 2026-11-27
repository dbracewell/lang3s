import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
	createSseHub,
	MAX_MISSED_PINGS,
	PING_INTERVAL_MS,
	type SSEClientCommand,
	type SSEWorkerMessage,
} from "#lib/workers/sse-worker.ts";

// Story 027-sse-session-lifecycle, criteria 2-5: the shared SSE worker hub.
//   criterion 2: logout closes the stream; it reopens only when a signed-in tab asks;
//                events are only delivered to ports tagged with the stream's user.
//   criterion 3: exponential backoff with jitter, reset after a successful open.
//   criterion 4: 401/403 stop reconnecting until a new connect; 503 backs off.
//   criterion 5: ports that stop answering pings are reaped; no ports -> no stream.

const STREAM_URL = "/api/stream";
const U1 = "user-alice";
const U2 = "user-bob";
const TEN_MINUTES = 10 * 60_000;
const encoder = new TextEncoder();

// ---------------------------------------------------------------------------
// Fake fetch: one FakeConnection per call, response and body under test control.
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
		// Swallow unhandled rejections from connections the hub abandoned.
		this.promise.catch(() => {});
		init?.signal?.addEventListener("abort", () => {
			// A late network result after abort: the request does not settle on abort.
			if (ignoreAbort) return;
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
		if (this.#bodyClosed || !this.#body) return;
		this.#body.enqueue(encoder.encode(text));
	}

	event(data: string): void {
		this.push(`data: ${data}\n\n`);
	}

	end(): void {
		if (this.#bodyClosed || !this.#body) return;
		this.#bodyClosed = true;
		this.#body.close();
	}
}

let connections: FakeConnection[] = [];
let fetchMock: ReturnType<typeof vi.fn>;
/** When set, every new connection is answered immediately with this outcome. */
let autoRespond: number | "reject" | null = null;
/** When set, aborting a request does not settle it (lets tests deliver stale results). */
let ignoreAbort = false;

function makeFetch() {
	connections = [];
	autoRespond = null;
	ignoreAbort = false;
	fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
		const conn = new FakeConnection(String(input), init);
		connections.push(conn);
		if (autoRespond === "reject") conn.reject();
		else if (autoRespond !== null) conn.respond(autoRespond);
		return conn.promise;
	});
	return fetchMock as unknown as typeof fetch;
}

const fetchCount = () => fetchMock.mock.calls.length;
const lastConn = () => connections[connections.length - 1]!;

// ---------------------------------------------------------------------------
// Fake MessagePort: records what the hub posts, lets the test send commands.
// ---------------------------------------------------------------------------

type Listener = (e: MessageEvent) => void;

class FakePort {
	readonly received: SSEWorkerMessage[] = [];
	onmessage: Listener | null = null;
	#listeners = new Set<Listener>();
	autoPong: boolean;
	start = vi.fn();
	close = vi.fn();
	postMessage = vi.fn((msg: SSEWorkerMessage) => {
		this.received.push(msg);
		if (this.autoPong && msg?.type === "ping") {
			queueMicrotask(() => this.send({ type: "pong" }));
		}
	});

	constructor({ autoPong = true }: { autoPong?: boolean } = {}) {
		this.autoPong = autoPong;
	}

	addEventListener(type: string, fn: Listener) {
		if (type === "message") this.#listeners.add(fn);
	}

	removeEventListener(type: string, fn: Listener) {
		if (type === "message") this.#listeners.delete(fn);
	}

	send(cmd: SSEClientCommand) {
		const event = { data: cmd } as MessageEvent<SSEClientCommand>;
		this.onmessage?.(event);
		for (const fn of this.#listeners) fn(event);
	}

	of<T extends SSEWorkerMessage["type"]>(type: T) {
		return this.received.filter((m) => m.type === type) as Extract<
			SSEWorkerMessage,
			{ type: T }
		>[];
	}

	/** Raw payloads of every `message` this port has received. */
	get events(): string[] {
		return this.of("message").map((m) => String(m.data));
	}
}

async function flush() {
	for (let i = 0; i < 10; i++) await vi.advanceTimersByTimeAsync(0);
}

function hubWith(...ports: FakePort[]) {
	const hub = createSseHub({ fetch: makeFetch(), random: () => 1 });
	for (const p of ports) hub.addPort(p as unknown as MessagePort);
	return hub;
}

/** Opens a stream for `user` via `port` and answers it with 200. */
async function connectOpen(port: FakePort, user = U1) {
	port.send({ type: "connect", userId: user });
	await flush();
	lastConn().respond(200);
	await flush();
	return lastConn();
}

beforeEach(() => {
	vi.useFakeTimers();
});

afterEach(() => {
	vi.clearAllTimers();
	vi.useRealTimers();
});

// ---------------------------------------------------------------------------

describe("sse-worker constants (criterion 5)", () => {
	it("criterion 5: pings every 30 seconds and reaps after 2 missed pings", () => {
		expect(PING_INTERVAL_MS).toBe(30_000);
		expect(MAX_MISSED_PINGS).toBe(2);
	});
});

describe("sse-worker connect and per-user delivery (criterion 2)", () => {
	it("criterion 2: adding a port alone does not open a stream", async () => {
		hubWith(new FakePort());
		await flush();
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);

		expect(fetchCount()).toBe(0);
	});

	it("criterion 2: the first connect opens exactly one stream to the default URL", async () => {
		const a = new FakePort();
		hubWith(a);

		a.send({ type: "connect", userId: U1 });
		await flush();

		expect(fetchCount()).toBe(1);
		expect(lastConn().url).toBe(STREAM_URL);
	});

	it("criterion 2: connect uses the URL the port sends", async () => {
		const a = new FakePort();
		hubWith(a);

		a.send({ type: "connect", userId: U1, url: "/api/stream?x=1" });
		await flush();

		expect(fetchCount()).toBe(1);
		expect(lastConn().url).toBe("/api/stream?x=1");
	});

	it("criterion 2: a 200 broadcasts open to the connected port", async () => {
		const a = new FakePort();
		hubWith(a);

		await connectOpen(a);

		expect(a.of("open")).toHaveLength(1);
	});

	it("criterion 2: a second connect for the same user and URL does not open another stream", async () => {
		const a = new FakePort();
		const b = new FakePort();
		hubWith(a, b);
		const conn = await connectOpen(a);

		a.send({ type: "connect", userId: U1 });
		b.send({ type: "connect", userId: U1 });
		await flush();

		expect(fetchCount()).toBe(1);
		expect(conn.aborted).toBe(false);
	});

	it("criterion 2: events reach every port tagged with the stream's user", async () => {
		const a = new FakePort();
		const b = new FakePort();
		hubWith(a, b);
		const conn = await connectOpen(a);
		b.send({ type: "connect", userId: U1 });
		await flush();

		conn.event('{"n":1}');
		await flush();

		expect(a.events).toEqual(['{"n":1}']);
		expect(b.events).toEqual(['{"n":1}']);
	});

	it("criterion 2 (security): a port that never sent connect receives no events", async () => {
		const a = new FakePort();
		const lurker = new FakePort();
		hubWith(a, lurker);
		const conn = await connectOpen(a);

		conn.event('{"secret":true}');
		await flush();

		expect(a.events).toEqual(['{"secret":true}']);
		expect(lurker.of("message")).toEqual([]);
	});

	it("criterion 2 (security): switching user aborts the old stream and opens a new one", async () => {
		const a = new FakePort();
		const b = new FakePort();
		hubWith(a, b);
		const first = await connectOpen(a, U1);

		b.send({ type: "connect", userId: U2 });
		await flush();

		expect(first.aborted).toBe(true);
		expect(fetchCount()).toBe(2);
	});

	it("criterion 2 (security): after a user switch, events go only to the new user's ports", async () => {
		const a = new FakePort();
		const b = new FakePort();
		hubWith(a, b);
		const first = await connectOpen(a, U1);
		first.event("for-alice");
		await flush();
		expect(a.events).toEqual(["for-alice"]);

		b.send({ type: "connect", userId: U2 });
		await flush();
		const second = lastConn();
		second.respond(200);
		await flush();
		second.event("for-bob");
		first.event("stale-alice");
		await flush();

		expect(b.events).toEqual(["for-bob"]);
		expect(a.events).toEqual(["for-alice"]);
	});

	it("criterion 2 (security): a port that re-tags itself to a new user only gets the new user's events", async () => {
		const a = new FakePort();
		const b = new FakePort();
		hubWith(a, b);
		await connectOpen(a, U1);
		b.send({ type: "connect", userId: U1 });
		await flush();

		// Tab B signs in as Bob.
		b.send({ type: "connect", userId: U2 });
		await flush();
		const second = lastConn();
		second.respond(200);
		await flush();
		second.event("bob-1");
		await flush();

		expect(b.events).toEqual(["bob-1"]);
		expect(a.events).toEqual([]);
	});
});

describe("sse-worker logout (criterion 2)", () => {
	it("criterion 2: logout aborts the stream and broadcasts closed/logout to every port", async () => {
		const a = new FakePort();
		const b = new FakePort();
		const c = new FakePort();
		hubWith(a, b, c);
		const conn = await connectOpen(a);
		b.send({ type: "connect", userId: U1 });
		await flush();

		b.send({ type: "logout" });
		await flush();

		expect(conn.aborted).toBe(true);
		for (const port of [a, b, c]) {
			expect(port.received).toContainEqual({
				type: "closed",
				reason: "logout",
			});
		}
	});

	it("criterion 2: after logout no reconnect happens, even after ten minutes", async () => {
		const a = new FakePort();
		hubWith(a);
		await connectOpen(a);

		a.send({ type: "logout" });
		await flush();
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);

		expect(fetchCount()).toBe(1);
	});

	it("criterion 2: logout during a pending reconnect cancels it", async () => {
		const a = new FakePort();
		hubWith(a);
		a.send({ type: "connect", userId: U1 });
		await flush();
		lastConn().reject();
		await flush();

		a.send({ type: "logout" });
		await flush();
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);

		expect(fetchCount()).toBe(1);
	});

	it("criterion 2: a signed-in connect after logout opens exactly one new stream", async () => {
		const a = new FakePort();
		hubWith(a);
		await connectOpen(a);
		a.send({ type: "logout" });
		await flush();
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);

		a.send({ type: "connect", userId: U1 });
		await flush();

		expect(fetchCount()).toBe(2);
	});

	it("criterion 2 (security): logout clears every port's user tag; only ports that connect again get events", async () => {
		const a = new FakePort();
		const b = new FakePort();
		hubWith(a, b);
		await connectOpen(a, U1);
		b.send({ type: "connect", userId: U1 });
		await flush();

		a.send({ type: "logout" });
		await flush();
		// A new user signs in in tab A only.
		a.send({ type: "connect", userId: U2 });
		await flush();
		const next = lastConn();
		next.respond(200);
		await flush();
		next.event("bob-only");
		await flush();

		expect(a.events).toEqual(["bob-only"]);
		expect(b.events).toEqual([]);
	});

	it("criterion 2 (security): even a re-login as the same user does not re-tag ports that did not ask", async () => {
		const a = new FakePort();
		const b = new FakePort();
		hubWith(a, b);
		await connectOpen(a, U1);
		b.send({ type: "connect", userId: U1 });
		await flush();

		b.send({ type: "logout" });
		await flush();
		a.send({ type: "connect", userId: U1 });
		await flush();
		const next = lastConn();
		next.respond(200);
		await flush();
		next.event("again");
		await flush();

		expect(a.events).toEqual(["again"]);
		expect(b.events).toEqual([]);
	});
});

describe("sse-worker reconnect backoff (criterion 3)", () => {
	const DELAYS = [2000, 4000, 8000, 16_000, 32_000, 60_000, 60_000];

	it("criterion 3: retry failures reconnect after 2s, 4s, 8s, 16s, 32s, then 60s, 60s", async () => {
		const a = new FakePort();
		hubWith(a);
		a.send({ type: "connect", userId: U1 });
		await flush();

		for (const [i, delay] of DELAYS.entries()) {
			const before = fetchCount();
			// Alternate network errors and 503s: both are retry failures.
			if (i % 2 === 0) lastConn().reject();
			else lastConn().respond(503);
			await flush();

			await vi.advanceTimersByTimeAsync(delay - 1);
			expect(fetchCount(), `no reconnect before ${delay}ms`).toBe(before);
			await vi.advanceTimersByTimeAsync(1);
			expect(fetchCount(), `reconnect at ${delay}ms`).toBe(before + 1);
		}
	});

	it("criterion 3: a failure broadcasts an error message to the connected port", async () => {
		const a = new FakePort();
		hubWith(a);
		a.send({ type: "connect", userId: U1 });
		await flush();

		lastConn().reject();
		await flush();

		expect(a.of("error")).toHaveLength(1);
		expect(typeof a.of("error")[0]!.data).toBe("string");
	});

	it("criterion 3: the stream ending after a 200 reconnects after 2 seconds", async () => {
		const a = new FakePort();
		hubWith(a);
		const conn = await connectOpen(a);

		conn.end();
		await flush();
		await vi.advanceTimersByTimeAsync(1999);
		expect(fetchCount()).toBe(1);
		await vi.advanceTimersByTimeAsync(1);

		expect(fetchCount()).toBe(2);
		expect(a.of("error").length).toBeGreaterThanOrEqual(1);
	});

	it("criterion 3: a successful open resets the delay to 2 seconds", async () => {
		const a = new FakePort();
		hubWith(a);
		a.send({ type: "connect", userId: U1 });
		await flush();

		for (const delay of [2000, 4000, 8000]) {
			lastConn().reject();
			await flush();
			await vi.advanceTimersByTimeAsync(delay);
		}
		expect(fetchCount()).toBe(4);

		lastConn().respond(200);
		await flush();
		lastConn().end();
		await flush();

		await vi.advanceTimersByTimeAsync(1999);
		expect(fetchCount()).toBe(4);
		await vi.advanceTimersByTimeAsync(1);
		expect(fetchCount()).toBe(5);

		// And the sequence grows again from there.
		lastConn().reject();
		await flush();
		await vi.advanceTimersByTimeAsync(3999);
		expect(fetchCount()).toBe(5);
		await vi.advanceTimersByTimeAsync(1);
		expect(fetchCount()).toBe(6);
	});

	it("criterion 3 (jitter): the injected random value scales the delay", async () => {
		const a = new FakePort();
		const hub = createSseHub({ fetch: makeFetch(), random: () => 0 });
		hub.addPort(a as unknown as MessagePort);
		a.send({ type: "connect", userId: U1 });
		await flush();

		lastConn().reject();
		await flush();
		await vi.advanceTimersByTimeAsync(999);
		expect(fetchCount()).toBe(1);
		await vi.advanceTimersByTimeAsync(1);
		expect(fetchCount()).toBe(2);
	});
});

describe("sse-worker 401/403/503 (criterion 4)", () => {
	it.each([401, 403])(
		"criterion 4: a %i broadcasts closed/unauthorized and stops reconnecting",
		async (status) => {
			const a = new FakePort();
			hubWith(a);
			a.send({ type: "connect", userId: U1 });
			await flush();

			lastConn().respond(status);
			await flush();
			await vi.advanceTimersByTimeAsync(TEN_MINUTES);

			expect(a.received).toContainEqual({
				type: "closed",
				reason: "unauthorized",
			});
			expect(fetchCount()).toBe(1);
		},
	);

	it.each([401, 403])(
		"criterion 4: after a %i, a new connect (new login) opens the stream again",
		async (status) => {
			const a = new FakePort();
			hubWith(a);
			a.send({ type: "connect", userId: U1 });
			await flush();
			lastConn().respond(status);
			await flush();
			await vi.advanceTimersByTimeAsync(TEN_MINUTES);

			a.send({ type: "connect", userId: U1 });
			await flush();

			expect(fetchCount()).toBe(2);
		},
	);

	it("criterion 4: a 401 after earlier retries also stops reconnecting", async () => {
		const a = new FakePort();
		hubWith(a);
		a.send({ type: "connect", userId: U1 });
		await flush();
		lastConn().respond(503);
		await flush();
		await vi.advanceTimersByTimeAsync(2000);
		expect(fetchCount()).toBe(2);

		lastConn().respond(401);
		await flush();
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);

		expect(fetchCount()).toBe(2);
	});

	it("criterion 4: a 503 is not treated as unauthorized and uses the backoff", async () => {
		const a = new FakePort();
		hubWith(a);
		a.send({ type: "connect", userId: U1 });
		await flush();

		lastConn().respond(503);
		await flush();

		expect(a.of("closed")).toEqual([]);
		await vi.advanceTimersByTimeAsync(1999);
		expect(fetchCount()).toBe(1);
		await vi.advanceTimersByTimeAsync(1);
		expect(fetchCount()).toBe(2);
	});
});

describe("sse-worker port reaping (criterion 5)", () => {
	it("criterion 5: every port gets a ping each PING_INTERVAL_MS, not before", async () => {
		const a = new FakePort();
		const idle = new FakePort();
		hubWith(a, idle);
		await connectOpen(a);

		await vi.advanceTimersByTimeAsync(PING_INTERVAL_MS - 1);
		expect(a.of("ping")).toHaveLength(0);
		await vi.advanceTimersByTimeAsync(1);
		expect(a.of("ping")).toHaveLength(1);
		expect(idle.of("ping")).toHaveLength(1);

		await vi.advanceTimersByTimeAsync(PING_INTERVAL_MS);
		expect(a.of("ping")).toHaveLength(2);
	});

	it("criterion 5: a port that misses MAX_MISSED_PINGS pings is removed at the next tick", async () => {
		const live = new FakePort();
		const dead = new FakePort({ autoPong: false });
		hubWith(live, dead);
		const conn = await connectOpen(live);
		dead.send({ type: "connect", userId: U1 });
		await flush();

		// Two missed pings (at 30s and 60s): still attached.
		await vi.advanceTimersByTimeAsync(2 * PING_INTERVAL_MS);
		conn.event("at-60s");
		await flush();
		expect(dead.events).toEqual(["at-60s"]);

		// Third tick (90s): reaped.
		await vi.advanceTimersByTimeAsync(PING_INTERVAL_MS);
		const pingsAtReap = dead.of("ping").length;
		const receivedAtReap = dead.received.length;
		conn.event("at-90s");
		await flush();
		await vi.advanceTimersByTimeAsync(5 * PING_INTERVAL_MS);

		expect(dead.received.length).toBe(receivedAtReap);
		expect(dead.of("ping").length).toBe(pingsAtReap);
		expect(dead.events).toEqual(["at-60s"]);
		expect(live.events).toEqual(["at-60s", "at-90s"]);
		expect(conn.aborted).toBe(false);
	});

	it("criterion 5: any message from the port resets its missed-ping count", async () => {
		const a = new FakePort({ autoPong: false });
		hubWith(a);
		const conn = await connectOpen(a);

		// Answer every second ping only: never two in a row missed.
		for (let tick = 1; tick <= 10; tick++) {
			await vi.advanceTimersByTimeAsync(PING_INTERVAL_MS);
			if (tick % 2 === 0) {
				if (tick % 4 === 0) a.send({ type: "connect", userId: U1 });
				else a.send({ type: "pong" });
				await flush();
			}
		}
		conn.event("still-here");
		await flush();

		expect(a.events).toEqual(["still-here"]);
		expect(conn.aborted).toBe(false);
	});

	it("criterion 5: a responsive port is never removed", async () => {
		const a = new FakePort();
		hubWith(a);
		const conn = await connectOpen(a);

		await vi.advanceTimersByTimeAsync(TEN_MINUTES);
		conn.event("after-ten-minutes");
		await flush();

		expect(a.events).toEqual(["after-ten-minutes"]);
		expect(a.of("ping").length).toBe(TEN_MINUTES / PING_INTERVAL_MS);
		expect(conn.aborted).toBe(false);
		expect(fetchCount()).toBe(1);
	});

	it("criterion 5: reaping the last port aborts the stream", async () => {
		const dead = new FakePort({ autoPong: false });
		hubWith(dead);
		const conn = await connectOpen(dead);

		await vi.advanceTimersByTimeAsync(3 * PING_INTERVAL_MS);
		await flush();

		expect(conn.aborted).toBe(true);
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);
		expect(fetchCount()).toBe(1);
	});

	it("criterion 5: reaping the last port during backoff stops all reconnects", async () => {
		const dead = new FakePort({ autoPong: false });
		hubWith(dead);
		autoRespond = "reject";
		dead.send({ type: "connect", userId: U1 });
		await flush();

		await vi.advanceTimersByTimeAsync(3 * PING_INTERVAL_MS);
		await flush();
		const afterReap = fetchCount();
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);

		expect(fetchCount()).toBe(afterReap);
	});

	it("criterion 5: reaping one of two ports keeps the stream open", async () => {
		const live = new FakePort();
		const dead = new FakePort({ autoPong: false });
		hubWith(live, dead);
		const conn = await connectOpen(live);

		await vi.advanceTimersByTimeAsync(4 * PING_INTERVAL_MS);

		expect(conn.aborted).toBe(false);
		expect(fetchCount()).toBe(1);
	});
});

describe("sse-worker unload (criterion 5)", () => {
	it("criterion 5: unload removes the port; the stream stays open while other ports remain", async () => {
		const a = new FakePort();
		const b = new FakePort();
		hubWith(a, b);
		const conn = await connectOpen(a);
		b.send({ type: "connect", userId: U1 });
		await flush();

		a.send({ type: "unload" });
		await flush();
		conn.event("only-b");
		await flush();

		expect(conn.aborted).toBe(false);
		expect(a.events).toEqual([]);
		expect(b.events).toEqual(["only-b"]);
	});

	it("criterion 5: unloading the last port aborts the stream", async () => {
		const a = new FakePort();
		const b = new FakePort();
		hubWith(a, b);
		const conn = await connectOpen(a);

		a.send({ type: "unload" });
		await flush();
		expect(conn.aborted).toBe(false);
		b.send({ type: "unload" });
		await flush();

		expect(conn.aborted).toBe(true);
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);
		expect(fetchCount()).toBe(1);
	});

	it("criterion 5: unloading the last port clears a pending reconnect", async () => {
		const a = new FakePort();
		hubWith(a);
		a.send({ type: "connect", userId: U1 });
		await flush();
		lastConn().reject();
		await flush();

		a.send({ type: "unload" });
		await flush();
		await vi.advanceTimersByTimeAsync(TEN_MINUTES);

		expect(fetchCount()).toBe(1);
	});

	it("criterion 5: an unloaded port receives no pings afterwards", async () => {
		const a = new FakePort();
		const b = new FakePort();
		hubWith(a, b);
		await connectOpen(b);

		a.send({ type: "unload" });
		await flush();
		await vi.advanceTimersByTimeAsync(3 * PING_INTERVAL_MS);

		expect(a.of("ping")).toEqual([]);
		expect(b.of("ping")).toHaveLength(3);
	});
});

// ---------------------------------------------------------------------------
// Story 027 review fixes: stale results from an abandoned fetch, and user tags after
// closed/unauthorized.
// ---------------------------------------------------------------------------

describe("sse-worker stale connections (criterion 2, security)", () => {
	const staleCases = [
		["resolves 200 with data", "ok"],
		["rejects", "reject"],
	] as const;

	it.each(staleCases)(
		"criterion 2 (security): connect, logout, then the first fetch %s: no port hears from it and nothing reconnects",
		async (_label, outcome) => {
			const a = new FakePort();
			const b = new FakePort();
			hubWith(a, b);
			ignoreAbort = true;
			a.send({ type: "connect", userId: U1 });
			await flush();
			const stale = lastConn();

			a.send({ type: "logout" });
			await flush();
			const receivedAfterLogout = [a.received.length, b.received.length];

			if (outcome === "ok") {
				stale.respond(200);
				await flush();
				stale.event("stale-alice");
				stale.end();
			} else {
				stale.reject();
			}
			await flush();
			await vi.advanceTimersByTimeAsync(TEN_MINUTES);

			for (const port of [a, b]) {
				const late = port.received
					.slice(receivedAfterLogout[port === a ? 0 : 1])
					.filter((m) => m.type !== "ping");
				expect(late).toEqual([]);
				expect(port.events).toEqual([]);
			}
			expect(fetchCount()).toBe(1);
		},
	);

	it.each(staleCases)(
		"criterion 2 (security): connect(U1) pending, connect(U2), then U1's fetch %s: U2's stream is unaffected",
		async (_label, outcome) => {
			const a = new FakePort();
			const b = new FakePort();
			hubWith(a, b);
			ignoreAbort = true;
			a.send({ type: "connect", userId: U1 });
			await flush();
			const stale = lastConn();

			b.send({ type: "connect", userId: U2 });
			await flush();
			const current = lastConn();
			expect(current).not.toBe(stale);
			current.respond(200);
			await flush();
			const bOpens = b.of("open").length;

			if (outcome === "ok") {
				stale.respond(200);
				await flush();
				stale.event("stale-alice");
				stale.end();
			} else {
				stale.reject();
			}
			await flush();
			current.event("for-bob");
			await flush();

			expect(b.events).toEqual(["for-bob"]);
			expect(a.events).toEqual([]);
			expect(b.of("error")).toEqual([]);
			expect(b.of("closed")).toEqual([]);
			expect(b.of("open")).toHaveLength(bOpens);
			expect(a.of("open")).toEqual([]);
			expect(a.of("error")).toEqual([]);
			expect(current.aborted).toBe(false);
			await vi.advanceTimersByTimeAsync(TEN_MINUTES);
			expect(fetchCount()).toBe(2);
		},
	);
});

describe("sse-worker user tags after closed/unauthorized (criteria 2, 4, security)", () => {
	it.each([401, 403])(
		"criteria 2, 4 (security): after a %i, a port that does not re-send connect gets no events from the next stream",
		async (status) => {
			const a = new FakePort();
			const b = new FakePort();
			const c = new FakePort();
			hubWith(a, b, c);
			a.send({ type: "connect", userId: U1 });
			b.send({ type: "connect", userId: U1 });
			await flush();
			lastConn().respond(status);
			await flush();
			expect(b.received).toContainEqual({
				type: "closed",
				reason: "unauthorized",
			});

			// Only tab C signs in again (same user id as the old tags).
			c.send({ type: "connect", userId: U1 });
			await flush();
			const next = lastConn();
			next.respond(200);
			await flush();
			next.event("after-relogin");
			await flush();

			expect(c.events).toEqual(["after-relogin"]);
			expect(a.events).toEqual([]);
			expect(b.events).toEqual([]);
			expect(a.of("open")).toEqual([]);
			expect(b.of("open")).toEqual([]);
		},
	);
});
