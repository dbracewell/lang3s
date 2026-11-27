import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GET } from "./+server.ts";

// Story 025-auth-rate-limits, criteria 3 and 6: GET /api/verify counts every request per client IP
// (`ip:<getClientAddress()>`) in the real `verifyLimiter`, and once 100 requests fall in 60s it answers 429
// without calling `auth.api.verifyApiKey`.

/** The parts of `#lib/server/rate-limit.ts` these tests use. */
type RateLimitModule = { verifyLimiter?: { reset(): void } };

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
