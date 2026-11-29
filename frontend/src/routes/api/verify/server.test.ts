import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GET } from "./+server.ts";

// Story 025-auth-rate-limits, criteria 3 and 6: GET /api/verify counts every request per client IP
// (`ip:<getClientAddress()>`) in the real `verifyLimiter`, and once 100 requests fall in 60s it answers 429
// without calling `auth.api.verifyApiKey`.

/** The parts of `#lib/server/rate-limit.ts` these tests use. */
type RateLimitModule = { verifyLimiter?: { reset(): void } };

// Story 044-rate-limit-client-keying: /api/verify reads SYSTEM_KEY to decide whether to trust the backend's
// x-lang3s-client-ip header. The getter lets each test change it.
const env = vi.hoisted(() => ({
	SYSTEM_KEY: undefined as string | undefined,
}));

vi.mock("$app/env/private", () => ({
	get SYSTEM_KEY() {
		return env.SYSTEM_KEY;
	},
	ORIGIN: "http://localhost:5173",
}));

// The real node:crypto, with `timingSafeEqual` wrapped so the tests can see the system key is compared in
// constant time (story 044, criterion 2).
const crypto = vi.hoisted(() => ({
	timingSafeEqualCalls: [] as [Uint8Array, Uint8Array][],
}));

vi.mock("node:crypto", async (importOriginal) => {
	const actual = await importOriginal<typeof import("node:crypto")>();
	const timingSafeEqual: typeof actual.timingSafeEqual = (a, b) => {
		crypto.timingSafeEqualCalls.push([a as Uint8Array, b as Uint8Array]);
		return actual.timingSafeEqual(a, b);
	};
	return {
		...actual,
		default: { ...actual, timingSafeEqual },
		timingSafeEqual,
	};
});

const mocks = vi.hoisted(() => ({
	rateLimit: { module: undefined as RateLimitModule | undefined },
	verifyApiKey: vi.fn(),
	getSession: vi.fn(),
}));

vi.mock("#lib/server/auth.ts", () => ({
	auth: {
		api: {
			verifyApiKey: mocks.verifyApiKey,
			getSession: mocks.getSession,
		},
	},
	getPermissionsForRole: () => ({}),
}));

// The REAL rate limiter, captured so each test can reset the singleton. It is not imported directly because
// this file must not import src/lib/server at runtime (dependency-cruiser `no-server-code-in-client`).
vi.mock("#lib/server/rate-limit.ts", async (importOriginal) => {
	const actual = await importOriginal<RateLimitModule>();
	mocks.rateLimit.module = actual;
	return actual;
});

type Event = Parameters<typeof GET>[0];

const T0 = new Date("2026-01-01T00:00:00.000Z").getTime();
const KEY = "lang3s-api-key-abcdef";

function at(offsetMs: number): void {
	vi.setSystemTime(T0 + offsetMs);
}

function get(ip: string, apiKey: string | null = KEY): Promise<Response> {
	const headers = new Headers();
	if (apiKey !== null) headers.set("lang3s-api-key", apiKey);
	const request = new Request("http://localhost:5173/api/verify", {
		headers,
	});
	return Promise.resolve(
		GET({ request, getClientAddress: () => ip } as unknown as Event),
	);
}

async function sendTimes(
	n: number,
	ip: string,
	apiKey: string | null = KEY,
): Promise<number[]> {
	const statuses: number[] = [];
	for (let i = 0; i < n; i++) statuses.push((await get(ip, apiKey)).status);
	return statuses;
}

beforeEach(() => {
	env.SYSTEM_KEY = undefined;
	crypto.timingSafeEqualCalls.length = 0;
	vi.useFakeTimers({ toFake: ["Date"] });
	at(0);
	mocks.rateLimit.module?.verifyLimiter?.reset();
	mocks.verifyApiKey.mockResolvedValue({ valid: true, error: null });
	mocks.getSession.mockResolvedValue({
		user: { id: "user-1", role: "user" },
	});
});

afterEach(() => {
	vi.useRealTimers();
	vi.resetAllMocks();
});

describe("criterion 3: /api/verify is limited to 100 requests per IP per minute", () => {
	it("lets 100 requests from one IP through to verifyApiKey", async () => {
		const statuses = await sendTimes(100, "203.0.113.1");
		expect(statuses.every((s) => s !== 429)).toBe(true);
		expect(mocks.verifyApiKey).toHaveBeenCalledTimes(100);
	});

	it("answers request 101 with 429 and does not call verifyApiKey", async () => {
		await sendTimes(100, "203.0.113.1");
		const res = await get("203.0.113.1");
		expect(res.status).toBe(429);
		expect(mocks.verifyApiKey).toHaveBeenCalledTimes(100);
	});

	it("does not report a refused request as valid", async () => {
		await sendTimes(100, "203.0.113.1");
		const res = await get("203.0.113.1");
		expect(res.status).toBe(429);
		const body = (await res.json().catch(() => ({}))) as {
			valid?: unknown;
		};
		expect(body.valid).not.toBe(true);
	});

	it("answers a refused request with exactly { valid: false }", async () => {
		await sendTimes(100, "203.0.113.1");
		const res = await get("203.0.113.1");
		expect(res.status).toBe(429);
		expect(await res.json()).toEqual({ valid: false });
	});

	it("keeps refusing for the rest of the window", async () => {
		await sendTimes(100, "203.0.113.1");
		at(59_999);
		expect((await get("203.0.113.1")).status).toBe(429);
		expect(mocks.verifyApiKey).toHaveBeenCalledTimes(100);
	});

	it("does not affect another IP", async () => {
		await sendTimes(100, "203.0.113.1");
		expect((await get("203.0.113.1")).status).toBe(429);
		const res = await get("198.51.100.2");
		expect(res.status).toBe(200);
		expect(mocks.verifyApiKey).toHaveBeenCalledTimes(101);
	});

	it("allows the IP again once 60s have passed", async () => {
		await sendTimes(100, "203.0.113.1");
		expect((await get("203.0.113.1")).status).toBe(429);
		at(60_000);
		const res = await get("203.0.113.1");
		expect(res.status).toBe(200);
		expect(mocks.verifyApiKey).toHaveBeenCalledTimes(101);
	});

	it("counts requests without the lang3s-api-key header", async () => {
		const statuses = await sendTimes(100, "203.0.113.1", null);
		expect(statuses.every((s) => s !== 429)).toBe(true);
		expect(mocks.verifyApiKey).not.toHaveBeenCalled();
		const res = await get("203.0.113.1");
		expect(res.status).toBe(429);
		expect(mocks.verifyApiKey).not.toHaveBeenCalled();
	});

	it("refuses a keyless request once the IP is over the limit", async () => {
		await sendTimes(100, "203.0.113.1");
		expect((await get("203.0.113.1", null)).status).toBe(429);
	});

	it("still answers a valid key normally under the limit", async () => {
		const res = await get("203.0.113.1");
		expect(res.status).toBe(200);
		expect(await res.json()).toMatchObject({
			valid: true,
			id: "user-1",
			role: "user",
		});
	});
});

// ---------------------------------------------------------------------------------------------------------------------
// Story 044-rate-limit-client-keying, criteria 2 and 3: the backend sends `x-lang3s-system-key` and the caller's IP in
// `x-lang3s-client-ip`. Only when the system key matches SYSTEM_KEY is the limit keyed on that client IP; otherwise
// the header is ignored and the limit stays on `getClientAddress()`.
// ---------------------------------------------------------------------------------------------------------------------

const SYSTEM_KEY =
	"9c1e5b2d4f6a8c0e1b3d5f7a9c2e4b6d9c1e5b2d4f6a8c0e1b3d5f7a9c2e4b6d";
/** The backend's own connection address: every request it forwards arrives from here. */
const BACKEND = "10.0.0.5";
const CLIENT_A = "203.0.113.10";
const CLIENT_B = "198.51.100.20";

type Via = {
	address: string;
	systemKey?: string | null;
	clientIp?: string | null;
	apiKey?: string | null;
};

function getVia({
	address,
	systemKey = null,
	clientIp = null,
	apiKey = KEY,
}: Via): Promise<Response> {
	const headers = new Headers();
	if (apiKey !== null) headers.set("lang3s-api-key", apiKey);
	if (systemKey !== null) headers.set("x-lang3s-system-key", systemKey);
	if (clientIp !== null) headers.set("x-lang3s-client-ip", clientIp);
	const request = new Request("http://localhost:5173/api/verify", {
		headers,
	});
	return Promise.resolve(
		GET({ request, getClientAddress: () => address } as unknown as Event),
	);
}

async function sendVia(n: number, via: Via | ((i: number) => Via)) {
	const statuses: number[] = [];
	for (let i = 0; i < n; i++) {
		statuses.push(
			(await getVia(typeof via === "function" ? via(i) : via)).status,
		);
	}
	return statuses;
}

/** A different, valid spoofed IPv4 address for each request. */
function spoofed(i: number): string {
	return `192.0.2.${(i % 250) + 1}`;
}

describe("story 044 criterion 2: with the system key, the limit keys on x-lang3s-client-ip", () => {
	beforeEach(() => {
		env.SYSTEM_KEY = SYSTEM_KEY;
	});

	it("refuses client A's 101st request through the backend, while client B is unaffected", async () => {
		const forA = {
			address: BACKEND,
			systemKey: SYSTEM_KEY,
			clientIp: CLIENT_A,
		};
		const forB = {
			address: BACKEND,
			systemKey: SYSTEM_KEY,
			clientIp: CLIENT_B,
		};

		const statuses = await sendVia(100, forA);
		expect(statuses.every((s) => s === 200)).toBe(true);

		expect((await getVia(forA)).status).toBe(429);
		const resB = await getVia(forB);
		expect(resB.status).toBe(200);
		expect(await resB.json()).toMatchObject({ valid: true, id: "user-1" });
		expect(mocks.verifyApiKey).toHaveBeenCalledTimes(101);
	});

	it("refuses 100 bad-key requests for client A without locking out client B", async () => {
		mocks.verifyApiKey.mockResolvedValue({ valid: false, error: null });
		const forA = {
			address: BACKEND,
			systemKey: SYSTEM_KEY,
			clientIp: CLIENT_A,
		};
		await sendVia(100, forA);
		expect((await getVia(forA)).status).toBe(429);

		mocks.verifyApiKey.mockResolvedValue({ valid: true, error: null });
		const resB = await getVia({
			address: BACKEND,
			systemKey: SYSTEM_KEY,
			clientIp: CLIENT_B,
		});
		expect(resB.status).toBe(200);
		expect(await resB.json()).toMatchObject({ valid: true });
	});

	it("gives each of 3 clients through the backend its own 100 requests", async () => {
		const statuses = await sendVia(300, (i) => ({
			address: BACKEND,
			systemKey: SYSTEM_KEY,
			clientIp: `203.0.113.${(i % 3) + 1}`,
		}));
		expect(statuses.every((s) => s === 200)).toBe(true);
	});

	it("does not count system-keyed requests against the backend's own address", async () => {
		await sendVia(100, {
			address: BACKEND,
			systemKey: SYSTEM_KEY,
			clientIp: CLIENT_A,
		});
		expect((await getVia({ address: BACKEND })).status).toBe(200);
	});

	it("keys on the client IP itself, so client A is also limited when connecting directly", async () => {
		await sendVia(100, {
			address: BACKEND,
			systemKey: SYSTEM_KEY,
			clientIp: CLIENT_A,
		});
		expect((await getVia({ address: CLIENT_A })).status).toBe(429);
	});

	it("keys IPv6 client IPs too", async () => {
		const forA = {
			address: BACKEND,
			systemKey: SYSTEM_KEY,
			clientIp: "2001:db8::a",
		};
		await sendVia(100, forA);
		expect((await getVia(forA)).status).toBe(429);
		expect(
			(
				await getVia({
					address: BACKEND,
					systemKey: SYSTEM_KEY,
					clientIp: "2001:db8::b",
				})
			).status,
		).toBe(200);
	});

	it("compares the system key in constant time with equal-length digests", async () => {
		await getVia({
			address: BACKEND,
			systemKey: SYSTEM_KEY,
			clientIp: CLIENT_A,
		});
		expect(crypto.timingSafeEqualCalls.length).toBeGreaterThanOrEqual(1);
		for (const [a, b] of crypto.timingSafeEqualCalls) {
			expect(a.byteLength).toBe(32);
			expect(b.byteLength).toBe(32);
		}
	});

	it.each([
		["of the same length", `${SYSTEM_KEY.slice(0, -1)}0`],
		["of a different length", "short-wrong-key"],
	])(
		"compares a wrong system key %s in constant time with 32-byte digests",
		async (_label, systemKey) => {
			const res = await getVia({
				address: BACKEND,
				systemKey,
				clientIp: CLIENT_A,
			});
			expect(res.status).toBe(200);
			expect(crypto.timingSafeEqualCalls.length).toBeGreaterThanOrEqual(
				1,
			);
			for (const [a, b] of crypto.timingSafeEqualCalls) {
				expect(a.byteLength).toBe(32);
				expect(b.byteLength).toBe(32);
			}
		},
	);

	it.each([
		["missing", null],
		["empty", ""],
		["not an IP", "not-an-ip"],
		["a list of IPs", `${CLIENT_A}, ${CLIENT_B}`],
		["an IP with a port", `${CLIENT_A}:4000`],
	])(
		"falls back to the connection address when the client IP is %s",
		async (_label, clientIp) => {
			const statuses = await sendVia(100, {
				address: BACKEND,
				systemKey: SYSTEM_KEY,
				clientIp,
			});
			expect(statuses.every((s) => s === 200)).toBe(true);
			expect(
				(
					await getVia({
						address: BACKEND,
						systemKey: SYSTEM_KEY,
						clientIp,
					})
				).status,
			).toBe(429);
			// The backend's address is limited; a real client IP through the backend is not.
			expect((await getVia({ address: BACKEND })).status).toBe(429);
			expect(
				(
					await getVia({
						address: BACKEND,
						systemKey: SYSTEM_KEY,
						clientIp: CLIENT_B,
					})
				).status,
			).toBe(200);
		},
	);
});

describe("story 044 criterion 3: without a matching system key, x-lang3s-client-ip is ignored", () => {
	beforeEach(() => {
		env.SYSTEM_KEY = SYSTEM_KEY;
	});

	it.each([
		["no system key", null],
		["a wrong system key", `${SYSTEM_KEY.slice(0, -1)}0`],
		["a wrong system key of another length", "short-wrong-key"],
		["an empty system key", ""],
	])(
		"limits rotating spoofed client IPs per connection address with %s",
		async (_label, systemKey) => {
			const statuses = await sendVia(100, (i) => ({
				address: "203.0.113.66",
				systemKey,
				clientIp: spoofed(i),
			}));
			expect(statuses.every((s) => s === 200)).toBe(true);

			const res = await getVia({
				address: "203.0.113.66",
				systemKey,
				clientIp: spoofed(100),
			});
			expect(res.status).toBe(429);
			expect(await res.json()).toEqual({ valid: false });
			expect(mocks.verifyApiKey).toHaveBeenCalledTimes(100);
		},
	);

	it("does not let a spoofed header lock out the spoofed client", async () => {
		await sendVia(100, {
			address: "203.0.113.66",
			systemKey: "wrong",
			clientIp: CLIENT_A,
		});
		expect((await getVia({ address: CLIENT_A })).status).toBe(200);
		expect(
			(
				await getVia({
					address: BACKEND,
					systemKey: SYSTEM_KEY,
					clientIp: CLIENT_A,
				})
			).status,
		).toBe(200);
	});

	it("does not throw on a wrong system key of another length", async () => {
		const res = await getVia({
			address: "203.0.113.66",
			systemKey: "x",
			clientIp: CLIENT_A,
		});
		expect(res.status).toBe(200);
	});
});

describe("story 044 criterion 3: an empty or unset SYSTEM_KEY never authorizes the client IP header", () => {
	it.each([
		["empty", ""],
		["unset", undefined],
	])(
		"with SYSTEM_KEY %s, an empty system key header is still limited per connection address",
		async (_label, systemKey) => {
			env.SYSTEM_KEY = systemKey;
			const statuses = await sendVia(100, (i) => ({
				address: "203.0.113.77",
				systemKey: "",
				clientIp: spoofed(i),
			}));
			expect(statuses.every((s) => s === 200)).toBe(true);
			expect(
				(
					await getVia({
						address: "203.0.113.77",
						systemKey: "",
						clientIp: spoofed(100),
					})
				).status,
			).toBe(429);
		},
	);

	it.each([
		["empty", ""],
		["unset", undefined],
	])(
		"with SYSTEM_KEY %s, any system key header is still limited per connection address",
		async (_label, systemKey) => {
			env.SYSTEM_KEY = systemKey;
			await sendVia(100, (i) => ({
				address: "203.0.113.78",
				systemKey: SYSTEM_KEY,
				clientIp: spoofed(i),
			}));
			expect(
				(
					await getVia({
						address: "203.0.113.78",
						systemKey: SYSTEM_KEY,
						clientIp: spoofed(100),
					})
				).status,
			).toBe(429);
		},
	);
});
