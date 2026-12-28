import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
	closeSseStreams,
	MAX_SSE_LISTENERS,
	MAX_SSE_LISTENERS_PER_USER,
	resetSseListenersForTests,
	sseEmitter,
	sseListenerCount,
	subscribeSse,
} from "#lib/features/common/events/lib/event-emitter.ts";
import type { EventMessage } from "#lib/features/common/events/schemas.ts";
import { GET, OPTIONS } from "./+server.ts";

// Story 005-stream-route-sse-tests: GET (SSE subscribe) and OPTIONS handlers of /api/stream.

// The origin of the current request, which is not ORIGIN (story 181).
const CURRENT_ORIGIN = "https://second.test.example";

vi.mock("$app/env/private", () => ({
	ORIGIN: "https://lang3s.test.example",
	SYSTEM_KEY: "unused-system-key",
	ADMIN_PASSPHRASE: "unused-admin-passphrase",
}));

// Story 027-sse-session-lifecycle: GET re-checks the session through better-auth.
// The real module opens SQLite, so it is replaced by a controllable getSession.
const authMock = vi.hoisted(() => ({ getSession: vi.fn() }));
const redisMock = vi.hoisted(() => ({
	ensureRedisEventSubscriber: vi.fn(),
}));

vi.mock("#lib/server/auth.ts", () => ({
	auth: { api: { getSession: authMock.getSession } },
	currentOrigin: () => "https://second.test.example",
}));

vi.mock("#lib/server/redis-events.ts", () => ({
	ensureRedisEventSubscriber: redisMock.ensureRedisEventSubscriber,
}));

type HandlerEvent = Parameters<typeof GET>[0];
type Locals = {
	user?: { id: string; banned?: boolean | null } | null;
	session?: { id: string } | null;
};

const USER_ID = "user-alice";
const OTHER_USER_ID = "user-bob";
const CONNECTED_CHUNK =
	'data: {"type":"connection:status","payload":{"status":true}}\n\n';

const decoder = new TextDecoder();

/** Open streams/controllers created by a test, torn down in afterEach. */
let openControllers: AbortController[] = [];
let openReaders: ReadableStreamDefaultReader<Uint8Array>[] = [];

const SESSION_COOKIE = "better-auth.session_token=tok-alice";

function makeEvent(locals: Locals, controller = new AbortController()) {
	openControllers.push(controller);
	const request = new Request("http://localhost:5173/api/stream", {
		method: "GET",
		headers: { cookie: SESSION_COOKIE },
		signal: controller.signal,
	});
	return {
		event: {
			request,
			locals,
			url: new URL(request.url),
		} as unknown as HandlerEvent,
		controller,
	};
}

async function get(locals: Locals, controller?: AbortController) {
	const { event, controller: ctrl } = makeEvent(locals, controller);
	const response = (await GET(event)) as Response;
	return { response, controller: ctrl };
}

function reader(response: Response) {
	const r = response.body!.getReader();
	openReaders.push(r);
	return r;
}

/**
 * The outstanding `read()` per reader. A read abandoned as "pending" (see
 * `settledOrPending`) still consumes the next chunk, so later `readChunk` calls
 * reuse it instead of queueing a second read that would wait for the chunk after.
 */
const pendingReads = new WeakMap<
	ReadableStreamDefaultReader<Uint8Array>,
	Promise<ReadableStreamReadResult<Uint8Array>>
>();

async function readChunk(r: ReadableStreamDefaultReader<Uint8Array>) {
	let p = pendingReads.get(r);
	if (!p) {
		p = r.read();
		pendingReads.set(r, p);
	}
	const read = p;
	let result: ReadableStreamReadResult<Uint8Array>;
	try {
		result = await read;
	} finally {
		if (pendingReads.get(r) === read) pendingReads.delete(r);
	}
	const { value, done } = result;
	return { text: value ? decoder.decode(value) : undefined, done };
}

/** Resolves to "pending" if the read has not settled after microtasks drain. */
async function settledOrPending<T>(p: Promise<T>): Promise<T | "pending"> {
	const marker = Symbol("pending");
	const result = await Promise.race([
		p,
		new Promise<typeof marker>((resolve) =>
			queueMicrotask(() =>
				queueMicrotask(() => queueMicrotask(() => resolve(marker))),
			),
		),
	]);
	return result === marker ? "pending" : (result as T);
}

function fillGlobal(n: number) {
	for (let i = 0; i < n; i++) subscribeSse(() => {});
}

function fillUser(userId: string, n: number) {
	for (let i = 0; i < n; i++) subscribeSse(() => {}, userId);
}

beforeEach(() => {
	resetSseListenersForTests();
	openControllers = [];
	openReaders = [];
	// By default a re-check never settles, so it neither keeps nor closes the stream.
	authMock.getSession.mockReset();
	authMock.getSession.mockImplementation(() => new Promise(() => {}));
	redisMock.ensureRedisEventSubscriber.mockReset();
});

afterEach(async () => {
	for (const r of openReaders) {
		try {
			await r.cancel();
		} catch {
			// already closed
		}
	}
	for (const c of openControllers) c.abort();
	resetSseListenersForTests();
	vi.useRealTimers();
});

describe("OPTIONS /api/stream (criterion 1)", () => {
	it("criterion 1: OPTIONS returns 200 with CORS headers for the current origin", async () => {
		const { event } = makeEvent({});
		const response = (await OPTIONS(event)) as Response;

		expect(response.status).toBe(200);
		expect(response.headers.get("Access-Control-Allow-Origin")).toBe(
			CURRENT_ORIGIN,
		);
		expect(response.headers.get("Access-Control-Allow-Methods")).toBe(
			"GET, OPTIONS",
		);
		expect(response.headers.get("Access-Control-Allow-Headers")).toBe("*");
	});

	it("criterion 1: resetSseListenersForTests() starts each test with zero listeners", () => {
		expect(sseListenerCount()).toBe(0);
		expect(sseListenerCount(USER_ID)).toBe(0);
	});
});

describe("GET /api/stream unauthenticated (criterion 2)", () => {
	it.each([
		["undefined user", {}],
		["null user", { user: null }],
	])(
		"criterion 2: GET with %s returns 401 Unauthorized and adds no listener",
		async (_label, locals) => {
			fillGlobal(3);
			const before = sseListenerCount();

			const { response } = await get(locals as Locals);

			expect(response.status).toBe(401);
			expect(await response.json()).toEqual({ message: "Unauthorized" });
			expect(sseListenerCount()).toBe(before);
			expect(redisMock.ensureRedisEventSubscriber).not.toHaveBeenCalled();
		},
	);
});

describe("GET /api/stream capacity limits (criterion 3)", () => {
	it("criterion 3: returns 503 SSE capacity reached when global count is MAX_SSE_LISTENERS", async () => {
		fillGlobal(MAX_SSE_LISTENERS);
		expect(sseListenerCount()).toBe(MAX_SSE_LISTENERS);

		const { response } = await get({ user: { id: USER_ID } });

		expect(response.status).toBe(503);
		expect(await response.json()).toEqual({
			message: "SSE capacity reached",
		});
		expect(sseListenerCount()).toBe(MAX_SSE_LISTENERS);
		expect(sseListenerCount(USER_ID)).toBe(0);
		expect(redisMock.ensureRedisEventSubscriber).not.toHaveBeenCalled();
	});

	it("criterion 3: accepts one below the global limit (boundary)", async () => {
		fillGlobal(MAX_SSE_LISTENERS - 1);

		const { response } = await get({ user: { id: USER_ID } });

		expect(response.status).toBe(200);
		expect(sseListenerCount()).toBe(MAX_SSE_LISTENERS);
		expect(sseListenerCount(USER_ID)).toBe(1);
		expect(redisMock.ensureRedisEventSubscriber).toHaveBeenCalledTimes(1);
	});

	it("criterion 3: returns 503 when the user already has MAX_SSE_LISTENERS_PER_USER while global is below its limit", async () => {
		fillUser(USER_ID, MAX_SSE_LISTENERS_PER_USER);
		expect(sseListenerCount()).toBe(MAX_SSE_LISTENERS_PER_USER);
		expect(sseListenerCount()).toBeLessThan(MAX_SSE_LISTENERS);

		const { response } = await get({ user: { id: USER_ID } });

		expect(response.status).toBe(503);
		expect(await response.json()).toEqual({
			message: "SSE capacity reached",
		});
		expect(sseListenerCount()).toBe(MAX_SSE_LISTENERS_PER_USER);
		expect(sseListenerCount(USER_ID)).toBe(MAX_SSE_LISTENERS_PER_USER);
	});

	it("criterion 3: accepts a user one below the per-user limit (boundary)", async () => {
		fillUser(USER_ID, MAX_SSE_LISTENERS_PER_USER - 1);

		const { response } = await get({ user: { id: USER_ID } });

		expect(response.status).toBe(200);
		expect(sseListenerCount(USER_ID)).toBe(MAX_SSE_LISTENERS_PER_USER);
	});

	it("criterion 3: another user's per-user limit does not block this user", async () => {
		fillUser(OTHER_USER_ID, MAX_SSE_LISTENERS_PER_USER);

		const { response } = await get({ user: { id: USER_ID } });

		expect(response.status).toBe(200);
		expect(sseListenerCount(USER_ID)).toBe(1);
	});
});

describe("GET /api/stream successful subscribe (criterion 4)", () => {
	it("criterion 4: returns 200 with SSE headers", async () => {
		const { response } = await get({ user: { id: USER_ID } });

		expect(response.status).toBe(200);
		expect(response.headers.get("Content-Type")).toBe("text/event-stream");
		expect(response.headers.get("Cache-Control")).toBe("no-cache");
		expect(response.headers.get("Connection")).toBe("keep-alive");
		expect(response.headers.get("X-Accel-Buffering")).toBe("no");
	});

	it("criterion 4: registers exactly one listener for the user", async () => {
		fillGlobal(2);
		await get({ user: { id: USER_ID } });

		expect(sseListenerCount()).toBe(3);
		expect(sseListenerCount(USER_ID)).toBe(1);
	});

	it("criterion 4: the first chunk is exactly the connection:status event", async () => {
		const { response } = await get({ user: { id: USER_ID } });
		const r = reader(response);

		const first = await readChunk(r);

		expect(first.done).toBe(false);
		expect(first.text).toBe(CONNECTED_CHUNK);
	});

	it("criterion 4: with fake timers a ':\\n\\n' heartbeat arrives after 15 seconds, not before", async () => {
		vi.useFakeTimers();
		const { response } = await get({ user: { id: USER_ID } });
		const r = reader(response);
		expect((await readChunk(r)).text).toBe(CONNECTED_CHUNK);

		const next = readChunk(r);
		await vi.advanceTimersByTimeAsync(14_999);
		expect(await settledOrPending(next)).toBe("pending");

		await vi.advanceTimersByTimeAsync(1);
		expect(await next).toEqual({ text: ":\n\n", done: false });

		const again = readChunk(r);
		await vi.advanceTimersByTimeAsync(15_000);
		expect(await again).toEqual({ text: ":\n\n", done: false });
	});
});

describe("GET /api/stream per-user event filtering (criterion 5, security)", () => {
	const broadcast: EventMessage = {
		type: "connection:status",
		payload: { status: false },
	};
	const own: EventMessage = {
		type: "chat-session:update",
		userId: USER_ID,
		payload: { session_id: "s-own", title: "mine", project_id: null },
	};
	const foreign: EventMessage = {
		type: "chat-session:update",
		userId: OTHER_USER_ID,
		payload: { session_id: "s-foreign", title: "theirs", project_id: null },
	};

	it("criterion 5: an event with no userId reaches the subscriber as data: JSON\\n\\n", async () => {
		const { response } = await get({ user: { id: USER_ID } });
		const r = reader(response);
		await readChunk(r);

		sseEmitter.emit("message", broadcast);

		expect((await readChunk(r)).text).toBe(
			`data: ${JSON.stringify(broadcast)}\n\n`,
		);
	});

	it("criterion 5: an event with the subscriber's own userId is delivered", async () => {
		const { response } = await get({ user: { id: USER_ID } });
		const r = reader(response);
		await readChunk(r);

		sseEmitter.emit("message", own);

		expect((await readChunk(r)).text).toBe(
			`data: ${JSON.stringify(own)}\n\n`,
		);
	});

	it("criterion 5 (security): an event with another user's userId is not delivered", async () => {
		const { response } = await get({ user: { id: USER_ID } });
		const r = reader(response);
		await readChunk(r);

		sseEmitter.emit("message", foreign);
		sseEmitter.emit("message", own);

		// The next chunk must be the own event: the foreign one was skipped.
		expect((await readChunk(r)).text).toBe(
			`data: ${JSON.stringify(own)}\n\n`,
		);
	});

	it("criterion 5 (security): a foreign-only event leaves the stream with nothing to read", async () => {
		const { response } = await get({ user: { id: USER_ID } });
		const r = reader(response);
		await readChunk(r);

		sseEmitter.emit("message", foreign);

		expect(await settledOrPending(readChunk(r))).toBe("pending");
	});

	it("criterion 5 (security): the other user's subscriber receives their own event but not ours", async () => {
		const alice = reader((await get({ user: { id: USER_ID } })).response);
		const bob = reader(
			(await get({ user: { id: OTHER_USER_ID } })).response,
		);
		await readChunk(alice);
		await readChunk(bob);

		sseEmitter.emit("message", own);
		sseEmitter.emit("message", foreign);

		expect((await readChunk(alice)).text).toBe(
			`data: ${JSON.stringify(own)}\n\n`,
		);
		expect((await readChunk(bob)).text).toBe(
			`data: ${JSON.stringify(foreign)}\n\n`,
		);
		expect(await settledOrPending(readChunk(alice))).toBe("pending");
	});
});

describe("GET /api/stream cleanup (criterion 6)", () => {
	it("criterion 6: aborting the request signal removes the subscriber", async () => {
		fillUser(USER_ID, 2);
		fillGlobal(1);
		const beforeUser = sseListenerCount(USER_ID);
		const beforeGlobal = sseListenerCount();

		const { controller } = await get({ user: { id: USER_ID } });
		expect(sseListenerCount(USER_ID)).toBe(beforeUser + 1);
		expect(sseListenerCount()).toBe(beforeGlobal + 1);

		controller.abort();

		expect(sseListenerCount(USER_ID)).toBe(beforeUser);
		expect(sseListenerCount()).toBe(beforeGlobal);
	});

	it("criterion 6: aborting closes the stream after the connection chunk", async () => {
		const { response, controller } = await get({ user: { id: USER_ID } });
		const r = reader(response);
		await readChunk(r);

		controller.abort();

		expect(await readChunk(r)).toEqual({ text: undefined, done: true });
	});

	it("criterion 6: aborting stops the heartbeat", async () => {
		vi.useFakeTimers();
		const timersBefore = vi.getTimerCount();
		const { response, controller } = await get({ user: { id: USER_ID } });
		// Story 027 adds a session re-check timer beside the heartbeat.
		expect(vi.getTimerCount()).toBeGreaterThan(timersBefore);
		const r = reader(response);
		await readChunk(r);

		controller.abort();

		expect(vi.getTimerCount()).toBe(timersBefore);
		await vi.advanceTimersByTimeAsync(60_000);
		expect(await readChunk(r)).toEqual({ text: undefined, done: true });
	});

	it("criterion 6: cancelling the response body removes the subscriber", async () => {
		fillUser(USER_ID, 1);
		const beforeUser = sseListenerCount(USER_ID);
		const beforeGlobal = sseListenerCount();

		const { response } = await get({ user: { id: USER_ID } });
		expect(sseListenerCount(USER_ID)).toBe(beforeUser + 1);

		await response.body!.cancel();

		expect(sseListenerCount(USER_ID)).toBe(beforeUser);
		expect(sseListenerCount()).toBe(beforeGlobal);
	});

	it("criterion 6: cancelling the response body stops the heartbeat", async () => {
		vi.useFakeTimers();
		const timersBefore = vi.getTimerCount();
		const { response } = await get({ user: { id: USER_ID } });
		// Story 027 adds a session re-check timer beside the heartbeat.
		expect(vi.getTimerCount()).toBeGreaterThan(timersBefore);

		await response.body!.cancel();

		expect(vi.getTimerCount()).toBe(timersBefore);
	});

	it("criterion 6: events emitted after abort are not delivered and do not throw", async () => {
		const { response, controller } = await get({ user: { id: USER_ID } });
		const r = reader(response);
		await readChunk(r);
		controller.abort();

		expect(() =>
			sseEmitter.emit("message", {
				type: "connection:status",
				payload: { status: true },
			}),
		).not.toThrow();
		expect(await readChunk(r)).toEqual({ text: undefined, done: true });
	});

	it("criterion 6: abort followed by cancel only removes the subscriber once", async () => {
		fillUser(USER_ID, 3);
		const { response, controller } = await get({ user: { id: USER_ID } });
		expect(sseListenerCount(USER_ID)).toBe(4);

		controller.abort();
		await response.body!.cancel().catch(() => {});
		controller.abort();

		expect(sseListenerCount(USER_ID)).toBe(3);
		expect(sseListenerCount()).toBe(3);
	});

	it("criterion 6: cleaning up one stream leaves the user's other stream subscribed", async () => {
		const first = await get({ user: { id: USER_ID } });
		const second = await get({ user: { id: USER_ID } });
		expect(sseListenerCount(USER_ID)).toBe(2);
		const r2 = reader(second.response);
		await readChunk(r2);

		first.controller.abort();

		expect(sseListenerCount(USER_ID)).toBe(1);
		const own: EventMessage = {
			type: "chat-session:update",
			userId: USER_ID,
			payload: { session_id: "s", title: "t", project_id: null },
		};
		sseEmitter.emit("message", own);
		expect((await readChunk(r2)).text).toBe(
			`data: ${JSON.stringify(own)}\n\n`,
		);
	});
});

// ---------------------------------------------------------------------------
// Story 027-sse-session-lifecycle, criterion 1: GET re-checks the session every
// SESSION_RECHECK_MS (30s, within the 60s the story allows) and closes the stream
// when the session is gone, revoked (different session), the user changed or is
// banned, or the check itself fails (fail closed). No events follow a close.
// ---------------------------------------------------------------------------

const SESSION_ID = "session-alice-1";
const RECHECK_MS = 30_000;

const signedIn = (banned?: boolean | null): Locals => ({
	user: { id: USER_ID, ...(banned === undefined ? {} : { banned }) },
	session: { id: SESSION_ID },
});

const validSession = (overrides: { banned?: boolean | null } = {}) => ({
	user: { id: USER_ID, banned: false, ...overrides },
	session: { id: SESSION_ID, userId: USER_ID },
});

const ownEvent: EventMessage = {
	type: "chat-session:update",
	userId: USER_ID,
	payload: { session_id: "s-after", title: "after", project_id: null },
};

/** Reads every queued chunk until the stream ends or nothing more is ready. */
async function drain(r: ReadableStreamDefaultReader<Uint8Array>) {
	const texts: string[] = [];
	for (let i = 0; i < 20; i++) {
		const next = await settledOrPending(readChunk(r));
		if (next === "pending") return { texts, done: false };
		if (next.done) return { texts, done: true };
		texts.push(next.text ?? "");
	}
	return { texts, done: false };
}

describe("GET /api/stream session re-check interval (story 027 criterion 1)", () => {
	it("criterion 1: SESSION_RECHECK_MS is 30 seconds, within the 60 second limit", async () => {
		const { SESSION_RECHECK_MS } =
			await import("#lib/features/common/events/lib/sse-session.ts");
		expect(SESSION_RECHECK_MS).toBe(RECHECK_MS);
		expect(SESSION_RECHECK_MS).toBeLessThanOrEqual(60_000);
	});

	it("criterion 1: getSession is not called before 30s, then once at 30s and again at 60s", async () => {
		vi.useFakeTimers();
		authMock.getSession.mockResolvedValue(validSession());
		const { response } = await get(signedIn());
		const r = reader(response);
		await readChunk(r);

		await vi.advanceTimersByTimeAsync(RECHECK_MS - 1);
		expect(authMock.getSession).not.toHaveBeenCalled();

		await vi.advanceTimersByTimeAsync(1);
		expect(authMock.getSession).toHaveBeenCalledTimes(1);

		await vi.advanceTimersByTimeAsync(RECHECK_MS);
		expect(authMock.getSession).toHaveBeenCalledTimes(2);
	});

	it("criterion 1: getSession receives the stream request's headers (its session cookie)", async () => {
		vi.useFakeTimers();
		authMock.getSession.mockResolvedValue(validSession());
		const { event } = makeEvent(signedIn());
		const response = (await GET(event)) as Response;
		reader(response);

		await vi.advanceTimersByTimeAsync(RECHECK_MS);

		expect(authMock.getSession).toHaveBeenCalledTimes(1);
		const arg = authMock.getSession.mock.calls[0]![0] as {
			headers: Headers;
		};
		expect(arg.headers).toBe(event.request.headers);
		expect(arg.headers.get("cookie")).toBe(SESSION_COOKIE);
	});

	it("criterion 1: a still-valid, unbanned session keeps the stream open and delivering events", async () => {
		vi.useFakeTimers();
		authMock.getSession.mockResolvedValue(validSession());
		const { response } = await get(signedIn(false));
		const r = reader(response);
		await readChunk(r);

		await vi.advanceTimersByTimeAsync(2 * RECHECK_MS);
		expect(authMock.getSession).toHaveBeenCalledTimes(2);
		await drain(r); // heartbeats

		sseEmitter.emit("message", ownEvent);

		expect(await readChunk(r)).toEqual({
			text: `data: ${JSON.stringify(ownEvent)}\n\n`,
			done: false,
		});
		expect(sseListenerCount(USER_ID)).toBe(1);
	});

	it("criterion 1: banned null counts as not banned", async () => {
		vi.useFakeTimers();
		authMock.getSession.mockResolvedValue(validSession({ banned: null }));
		const { response } = await get(signedIn(null));
		const r = reader(response);
		await readChunk(r);

		await vi.advanceTimersByTimeAsync(RECHECK_MS);
		const drained = await drain(r);

		expect(drained.done).toBe(false);
		expect(sseListenerCount(USER_ID)).toBe(1);
	});
});

describe("GET /api/stream closes when the session ends (story 027 criterion 1, security)", () => {
	const closingCases: [string, () => void][] = [
		[
			"the session is gone (getSession resolves null)",
			() => authMock.getSession.mockResolvedValue(null),
		],
		[
			"the session was revoked and replaced (different session id)",
			() =>
				authMock.getSession.mockResolvedValue({
					...validSession(),
					session: { id: "session-alice-2", userId: USER_ID },
				}),
		],
		[
			"the cookie now belongs to a different user",
			() =>
				authMock.getSession.mockResolvedValue({
					user: { id: OTHER_USER_ID, banned: false },
					session: { id: SESSION_ID, userId: OTHER_USER_ID },
				}),
		],
		[
			"the user is banned",
			() =>
				authMock.getSession.mockResolvedValue(
					validSession({ banned: true }),
				),
		],
		[
			"the session check throws (fail closed)",
			() =>
				authMock.getSession.mockRejectedValue(
					new Error("database is locked"),
				),
		],
	];

	it.each(closingCases)(
		"criterion 1: closes the stream when %s",
		async (_label, arrange) => {
			vi.useFakeTimers();
			arrange();
			const { response } = await get(signedIn());
			const r = reader(response);
			await readChunk(r);
			expect(sseListenerCount(USER_ID)).toBe(1);

			await vi.advanceTimersByTimeAsync(RECHECK_MS);

			expect(authMock.getSession).toHaveBeenCalledTimes(1);
			expect(sseListenerCount(USER_ID)).toBe(0);
			expect(sseListenerCount()).toBe(0);
			const drained = await drain(r);
			expect(drained.done).toBe(true);
			expect(drained.texts.join("")).not.toContain("data:");
		},
	);

	it.each(closingCases)(
		"criterion 1 (security): no event for the user is delivered after closing because %s",
		async (_label, arrange) => {
			vi.useFakeTimers();
			arrange();
			const { response } = await get(signedIn());
			const r = reader(response);
			await readChunk(r);

			await vi.advanceTimersByTimeAsync(RECHECK_MS);
			sseEmitter.emit("message", ownEvent);
			sseEmitter.emit("message", {
				type: "connection:status",
				payload: { status: true },
			});

			const drained = await drain(r);
			expect(drained.done).toBe(true);
			expect(drained.texts.join("")).not.toContain("s-after");
			expect(drained.texts.join("")).not.toContain("data:");
		},
	);

	it.each(closingCases)(
		"criterion 1: clears the heartbeat and re-check timers when %s",
		async (_label, arrange) => {
			vi.useFakeTimers();
			arrange();
			const timersBefore = vi.getTimerCount();
			const { response } = await get(signedIn());
			reader(response);
			expect(vi.getTimerCount()).toBeGreaterThan(timersBefore);

			await vi.advanceTimersByTimeAsync(RECHECK_MS);

			expect(vi.getTimerCount()).toBe(timersBefore);
			await vi.advanceTimersByTimeAsync(5 * RECHECK_MS);
			expect(authMock.getSession).toHaveBeenCalledTimes(1);
		},
	);

	it("criterion 1: a session revoked after the first check closes the stream at the next check (60s), not before", async () => {
		vi.useFakeTimers();
		authMock.getSession
			.mockResolvedValueOnce(validSession())
			.mockResolvedValue(null);
		const { response } = await get(signedIn());
		const r = reader(response);
		await readChunk(r);

		await vi.advanceTimersByTimeAsync(2 * RECHECK_MS - 1);
		expect(sseListenerCount(USER_ID)).toBe(1);
		expect((await drain(r)).done).toBe(false);

		await vi.advanceTimersByTimeAsync(1);
		expect(authMock.getSession).toHaveBeenCalledTimes(2);
		expect(sseListenerCount(USER_ID)).toBe(0);
		expect((await drain(r)).done).toBe(true);
	});

	it("criterion 1: closing one user's revoked stream leaves another user's stream open", async () => {
		vi.useFakeTimers();
		authMock.getSession.mockImplementation(
			async ({ headers }: { headers: Headers }) =>
				headers.get("x-user") === OTHER_USER_ID
					? {
							user: { id: OTHER_USER_ID, banned: false },
							session: {
								id: "session-bob",
								userId: OTHER_USER_ID,
							},
						}
					: null,
		);
		const alice = reader((await get(signedIn())).response);
		const bobController = new AbortController();
		openControllers.push(bobController);
		const bobRequest = new Request("http://localhost:5173/api/stream", {
			method: "GET",
			headers: { "x-user": OTHER_USER_ID },
			signal: bobController.signal,
		});
		const bob = reader(
			(await GET({
				request: bobRequest,
				locals: {
					user: { id: OTHER_USER_ID },
					session: { id: "session-bob" },
				},
				url: new URL(bobRequest.url),
			} as unknown as HandlerEvent)) as Response,
		);
		await readChunk(alice);
		await readChunk(bob);

		await vi.advanceTimersByTimeAsync(RECHECK_MS);

		expect(sseListenerCount(USER_ID)).toBe(0);
		expect(sseListenerCount(OTHER_USER_ID)).toBe(1);
		expect((await drain(alice)).done).toBe(true);
		await drain(bob);
		const foreign: EventMessage = {
			type: "chat-session:update",
			userId: OTHER_USER_ID,
			payload: { session_id: "s-bob", title: "bob", project_id: null },
		};
		sseEmitter.emit("message", foreign);
		expect((await readChunk(bob)).text).toBe(
			`data: ${JSON.stringify(foreign)}\n\n`,
		);
	});
});

// ---------------------------------------------------------------------------
// Story 027 review fixes: banned users at connect time, fresh (uncached) session
// re-checks, a synchronously throwing getSession, and late re-check results after abort.
// ---------------------------------------------------------------------------

describe("GET /api/stream rejects a banned user up front (story 027 criteria 1, 4, security)", () => {
	it("criteria 1, 4: GET with locals.user.banned === true returns 403 Forbidden, adds no listener, starts no timers", async () => {
		vi.useFakeTimers();
		fillUser(USER_ID, 1);
		const beforeUser = sseListenerCount(USER_ID);
		const beforeGlobal = sseListenerCount();
		const timersBefore = vi.getTimerCount();

		const { response } = await get(signedIn(true));

		expect(response.status).toBe(403);
		expect(await response.json()).toEqual({ message: "Forbidden" });
		expect(sseListenerCount(USER_ID)).toBe(beforeUser);
		expect(sseListenerCount()).toBe(beforeGlobal);
		expect(vi.getTimerCount()).toBe(timersBefore);
		await vi.advanceTimersByTimeAsync(5 * RECHECK_MS);
		expect(authMock.getSession).not.toHaveBeenCalled();
		expect(redisMock.ensureRedisEventSubscriber).not.toHaveBeenCalled();
	});

	it.each([
		["false", false],
		["null", null],
		["undefined", undefined],
	])(
		"criteria 1, 4: GET with banned %s is still accepted (boundary)",
		async (_label, banned) => {
			const { response } = await get(
				signedIn(banned as boolean | null | undefined),
			);

			expect(response.status).toBe(200);
			expect(sseListenerCount(USER_ID)).toBe(1);
		},
	);
});

describe("GET /api/stream re-check bypasses session caches (story 027 criterion 1, security)", () => {
	it("criterion 1: getSession is called with the request headers and disableCookieCache/disableRefresh", async () => {
		vi.useFakeTimers();
		authMock.getSession.mockResolvedValue(validSession());
		const { event } = makeEvent(signedIn());
		const response = (await GET(event)) as Response;
		reader(response);

		await vi.advanceTimersByTimeAsync(RECHECK_MS);

		expect(authMock.getSession).toHaveBeenCalledTimes(1);
		expect(authMock.getSession).toHaveBeenCalledWith({
			headers: event.request.headers,
			query: { disableCookieCache: true, disableRefresh: true },
		});
		const arg = authMock.getSession.mock.calls[0]![0] as {
			headers: Headers;
		};
		expect(arg.headers).toBe(event.request.headers);
	});
});

describe("GET /api/stream re-check failure modes (story 027 criterion 1, fail closed)", () => {
	it("criterion 1: a getSession that throws synchronously closes the stream and nothing escapes the timer", async () => {
		vi.useFakeTimers();
		authMock.getSession.mockImplementation(() => {
			throw new Error("sync failure");
		});
		const timersBefore = vi.getTimerCount();
		const { response } = await get(signedIn());
		const r = reader(response);
		await readChunk(r);
		expect(sseListenerCount(USER_ID)).toBe(1);

		await expect(
			vi.advanceTimersByTimeAsync(RECHECK_MS),
		).resolves.not.toThrow();

		expect(authMock.getSession).toHaveBeenCalledTimes(1);
		expect(sseListenerCount(USER_ID)).toBe(0);
		expect(vi.getTimerCount()).toBe(timersBefore);
		const drained = await drain(r);
		expect(drained.done).toBe(true);
		expect(drained.texts.join("")).not.toContain("data:");
	});

	it.each([
		["resolves with a valid session", "valid"],
		["resolves with null", "null"],
		["rejects", "reject"],
	] as const)(
		"criterion 1: aborting while a re-check is pending, then it %s, does not throw or unsubscribe twice",
		async (_label, outcome) => {
			vi.useFakeTimers();
			fillUser(USER_ID, 2);
			let settle!: {
				resolve: (v: unknown) => void;
				reject: (e: unknown) => void;
			};
			authMock.getSession.mockImplementation(
				() =>
					new Promise((resolve, reject) => {
						settle = { resolve, reject };
					}),
			);
			const sibling = await get(signedIn());
			const { response, controller } = await get(signedIn());
			const r = reader(response);
			await readChunk(r);
			expect(sseListenerCount(USER_ID)).toBe(4);

			await vi.advanceTimersByTimeAsync(RECHECK_MS);
			expect(authMock.getSession).toHaveBeenCalledTimes(2);
			// The second call belongs to this stream; the sibling's stays pending.
			const lastSettle = settle;

			controller.abort();
			expect(sseListenerCount(USER_ID)).toBe(3);

			if (outcome === "valid") lastSettle.resolve(validSession());
			else if (outcome === "null") lastSettle.resolve(null);
			else lastSettle.reject(new Error("late failure"));
			await expect(vi.advanceTimersByTimeAsync(0)).resolves.not.toThrow();

			expect(sseListenerCount(USER_ID)).toBe(3);
			expect(sseListenerCount()).toBe(3);
			expect((await drain(r)).done).toBe(true);
			expect(sibling.response.status).toBe(200);
		},
	);
});

// Story 180-frontend-node-server, criterion 8: an open stream must not keep the server from shutting down.
describe("closeSseStreams", () => {
	it("ends every open stream and releases its listener and timers", async () => {
		vi.useFakeTimers();
		const readers = await Promise.all(
			[USER_ID, USER_ID, OTHER_USER_ID].map(async (id) =>
				reader((await get({ user: { id } })).response),
			),
		);
		expect(sseListenerCount()).toBe(3);

		closeSseStreams();

		expect(sseListenerCount()).toBe(0);
		expect(sseListenerCount(USER_ID)).toBe(0);
		expect(sseListenerCount(OTHER_USER_ID)).toBe(0);
		expect(vi.getTimerCount()).toBe(0);
		for (const r of readers) {
			expect(await drain(r)).toEqual({
				texts: [CONNECTED_CHUNK],
				done: true,
			});
		}
	});

	it("forgets a stream that has already ended", () => {
		const onClose = vi.fn();
		const unsubscribe = subscribeSse(() => {}, USER_ID, onClose);
		unsubscribe!();
		closeSseStreams();
		expect(onClose).not.toHaveBeenCalled();
	});
});
