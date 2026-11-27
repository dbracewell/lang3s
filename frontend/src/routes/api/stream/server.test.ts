import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EventMessage } from "#lib/features/common/events/schemas.ts";

// Story 004-stream-system-key, criteria 1 and 2: system publishers authenticate to
// POST /api/stream with SYSTEM_KEY, not ADMIN_PASSPHRASE.

const SYSTEM_KEY =
	"5b0e6c1f2a9d4e7b8c3a1f0e9d8c7b6a5b0e6c1f2a9d4e7b8c3a1f0e9d8c7b6a";
const ADMIN_PASSPHRASE = "d41d8cd98f00b204e9800998ecf8427e";

const env = vi.hoisted(() => ({
	SYSTEM_KEY: "",
	ADMIN_PASSPHRASE: "",
	ORIGIN: "http://localhost:5173",
}));

vi.mock("$app/env/private", () => ({
	get SYSTEM_KEY() {
		return env.SYSTEM_KEY;
	},
	get ADMIN_PASSPHRASE() {
		return env.ADMIN_PASSPHRASE;
	},
	get ORIGIN() {
		return env.ORIGIN;
	},
}));

// Story 027-sse-session-lifecycle: +server.ts imports better-auth for the GET session
// re-check. The real module opens SQLite at import time, so it is stubbed here.
vi.mock("#lib/server/auth.ts", () => ({
	auth: { api: { getSession: vi.fn(() => new Promise(() => {})) } },
}));

type Route = typeof import("./+server.ts");
type Locals = { user?: { id: string } | null };

const EVENT: EventMessage = {
	type: "chat-session:update",
	userId: "target-user-42",
	payload: { session_id: "s-1", title: "hello", project_id: null },
};

/** Fresh route module (and fresh rate limiter) for each test, with the current env. */
async function loadRoute(): Promise<Route> {
	vi.resetModules();
	return import("./+server.ts");
}

async function loadEmitter() {
	return import("#lib/features/common/events/lib/event-emitter.ts");
}

function post(
	route: Route,
	{
		key,
		locals = {},
		body = EVENT,
	}: { key?: string; locals?: Locals; body?: unknown },
): Promise<Response> {
	const headers = new Headers({ "Content-Type": "application/json" });
	if (key !== undefined) headers.set("x-lang3s-system-key", key);
	const request = new Request("http://localhost:5173/api/stream", {
		method: "POST",
		headers,
		body: JSON.stringify(body),
	});
	const event = { request, locals, url: new URL(request.url) };
	return route.POST(
		event as unknown as Parameters<Route["POST"]>[0],
	) as Promise<Response>;
}

let emitted: EventMessage[] = [];
let stopListening: () => void = () => {};

beforeEach(async () => {
	env.SYSTEM_KEY = SYSTEM_KEY;
	env.ADMIN_PASSPHRASE = ADMIN_PASSPHRASE;
	emitted = [];
	const { sseEmitter } = await loadEmitter();
	const listener = (message: EventMessage) => emitted.push(message);
	sseEmitter.on("message", listener);
	stopListening = () => sseEmitter.off("message", listener);
});

afterEach(() => {
	stopListening();
});

describe("POST /api/stream system publisher (criterion 1)", () => {
	it("criterion 1: anonymous request with x-lang3s-system-key equal to SYSTEM_KEY accepts a valid event", async () => {
		const route = await loadRoute();
		const response = await post(route, { key: SYSTEM_KEY });

		expect(response.status).toBe(200);
		expect(await response.json()).toEqual({ message: "Event accepted" });
	});

	it("criterion 1: the system publisher's event keeps its own userId", async () => {
		const route = await loadRoute();
		await post(route, { key: SYSTEM_KEY });

		expect(emitted).toEqual([EVENT]);
		expect(emitted[0].userId).toBe("target-user-42");
	});

	it("criterion 1: a system broadcast with no userId is emitted without one", async () => {
		const route = await loadRoute();
		const broadcast = {
			type: "connection:status",
			payload: { status: true },
		};
		const response = await post(route, {
			key: SYSTEM_KEY,
			body: broadcast,
		});

		expect(response.status).toBe(200);
		expect(emitted).toEqual([broadcast]);
	});

	it("criterion 1: the same anonymous request with the header equal to ADMIN_PASSPHRASE returns 401", async () => {
		const route = await loadRoute();
		const response = await post(route, { key: ADMIN_PASSPHRASE });

		expect(response.status).toBe(401);
		expect(emitted).toEqual([]);
	});

	it("criterion 1: an anonymous request with a wrong key returns 401", async () => {
		const route = await loadRoute();
		const response = await post(route, { key: `${SYSTEM_KEY}x` });

		expect(response.status).toBe(401);
		expect(emitted).toEqual([]);
	});

	it("criterion 1: an anonymous request with no header returns 401", async () => {
		const route = await loadRoute();
		const response = await post(route, {});

		expect(response.status).toBe(401);
		expect(emitted).toEqual([]);
	});

	it("criterion 1: a valid system key still rejects an invalid event body with 400", async () => {
		const route = await loadRoute();
		const response = await post(route, {
			key: SYSTEM_KEY,
			body: { payload: {} },
		});

		expect(response.status).toBe(400);
		expect(emitted).toEqual([]);
	});

	it("criterion 1 (security): a signed-in user sending ADMIN_PASSPHRASE cannot spoof another user's userId", async () => {
		const route = await loadRoute();
		const response = await post(route, {
			key: ADMIN_PASSPHRASE,
			locals: { user: { id: "signed-in-user" } },
		});

		expect(response.status).toBe(200);
		expect(emitted).toHaveLength(1);
		expect(emitted[0].userId).toBe("signed-in-user");
	});

	it("criterion 1 (security): a signed-in user with no key has userId overwritten with their own", async () => {
		const route = await loadRoute();
		const response = await post(route, {
			locals: { user: { id: "signed-in-user" } },
		});

		expect(response.status).toBe(200);
		expect(emitted[0].userId).toBe("signed-in-user");
	});
});

describe("POST /api/stream with SYSTEM_KEY empty (criterion 2)", () => {
	beforeEach(() => {
		env.SYSTEM_KEY = "";
	});

	it("criterion 2: an anonymous request with an empty header returns 401", async () => {
		const route = await loadRoute();
		const response = await post(route, { key: "" });

		expect(response.status).toBe(401);
		expect(emitted).toEqual([]);
	});

	it("criterion 2: an anonymous request with no header returns 401", async () => {
		const route = await loadRoute();
		const response = await post(route, {});

		expect(response.status).toBe(401);
		expect(emitted).toEqual([]);
	});

	it.each([
		["ADMIN_PASSPHRASE", ADMIN_PASSPHRASE],
		["the old SYSTEM_KEY", SYSTEM_KEY],
		["a single space", " "],
		["the string 'undefined'", "undefined"],
	])(
		"criterion 2: an anonymous request with the header set to %s returns 401",
		async (_label, key) => {
			const route = await loadRoute();
			const response = await post(route, { key });

			expect(response.status).toBe(401);
			expect(emitted).toEqual([]);
		},
	);
});
