import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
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

const MOCK_ORIGIN = "https://lang3s.test.example";

vi.mock("$app/env/private", () => ({
	ORIGIN: "https://lang3s.test.example",
	SYSTEM_KEY: "unused-system-key",
	ADMIN_PASSPHRASE: "unused-admin-passphrase",
}));

type HandlerEvent = Parameters<typeof GET>[0];
type Locals = { user?: { id: string } | null };

const USER_ID = "user-alice";
const OTHER_USER_ID = "user-bob";
const CONNECTED_CHUNK =
	'data: {"type":"connection:status","payload":{"status":true}}\n\n';

const decoder = new TextDecoder();

/** Open streams/controllers created by a test, torn down in afterEach. */
let openControllers: AbortController[] = [];
let openReaders: ReadableStreamDefaultReader<Uint8Array>[] = [];

function makeEvent(locals: Locals, controller = new AbortController()) {
	openControllers.push(controller);
	const request = new Request("http://localhost:5173/api/stream", {
		method: "GET",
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

async function readChunk(r: ReadableStreamDefaultReader<Uint8Array>) {
	const { value, done } = await r.read();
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
	it("criterion 1: OPTIONS returns 200 with CORS headers using the mocked ORIGIN", async () => {
		const { event } = makeEvent({});
		const response = (await OPTIONS(event)) as Response;

		expect(response.status).toBe(200);
		expect(response.headers.get("Access-Control-Allow-Origin")).toBe(
			MOCK_ORIGIN,
		);
		expect(response.headers.get("Access-Control-Allow-Methods")).toBe(
			"GET, POST, OPTIONS",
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
	});

	it("criterion 3: accepts one below the global limit (boundary)", async () => {
		fillGlobal(MAX_SSE_LISTENERS - 1);

		const { response } = await get({ user: { id: USER_ID } });

		expect(response.status).toBe(200);
		expect(sseListenerCount()).toBe(MAX_SSE_LISTENERS);
		expect(sseListenerCount(USER_ID)).toBe(1);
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
		expect(vi.getTimerCount()).toBe(timersBefore + 1);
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
		expect(vi.getTimerCount()).toBe(timersBefore + 1);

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
