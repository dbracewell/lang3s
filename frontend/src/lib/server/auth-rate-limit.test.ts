import { auth, db } from "#lib/server/auth.ts";
import {
	loginEmailLimiter,
	loginIpLimiter,
	RATE_LIMIT_MESSAGE,
} from "#lib/server/rate-limit.ts";
import { AUTH_DATABASE_URL, ORIGIN } from "$app/env/private";
import { betterAuth } from "better-auth";
import { APIError } from "better-auth/api";
import { getMigrations } from "better-auth/db/migration";
import { rmSync } from "node:fs";
import path from "node:path";
import {
	afterAll,
	afterEach,
	beforeAll,
	beforeEach,
	describe,
	expect,
	it,
	vi,
} from "vitest";

// Story 025-auth-rate-limits, criteria 1, 4, 5 and 6, against the REAL better-auth instance in `auth.ts` and a
// throwaway SQLite database (same setup as auth.test.ts). Sign-in limiting lives in better-auth's top-level
// hooks for `/sign-in/email`, so it covers `auth.api.signInEmail` (what `auth.remote.ts` calls) and the HTTP
// handler alike. Each attempt is keyed by `email:<lowercased email>` and `ip:<client ip>`, the IP coming from
// `getRequestEvent().getClientAddress()`, which is mocked here so each test controls it.

vi.mock("$app/env/private", async () => {
	const { mkdtempSync } = await import("node:fs");
	const { tmpdir } = await import("node:os");
	const { join } = await import("node:path");
	const dir = mkdtempSync(join(tmpdir(), "lang3s-auth-rate-limit-"));
	return {
		AUTH_DATABASE_URL: join(dir, "auth.db"),
		BETTER_AUTH_SECRET: "test-secret-0123456789abcdef0123456789abcdef",
		ORIGIN: "http://localhost:5173",
		ALLOWED_ORIGINS: undefined,
		JWT_ISSUER: undefined,
		ADMIN_PASSPHRASE: "correct-horse-battery-staple",
		ADDRESS_HEADER: undefined,
	};
});

/**
 * How the mocked `getRequestEvent` behaves: `"event"` returns a request event whose `getClientAddress()` returns
 * `client.ip`; `"addressThrows"` returns an event whose `getClientAddress()` throws; `"noEvent"` returns
 * undefined; `"eventThrows"` throws, as SvelteKit's does outside a request.
 */
type EventMode = "event" | "addressThrows" | "noEvent" | "eventThrows";

const client = vi.hoisted(() => ({
	ip: "203.0.113.1",
	mode: "event" as "event" | "addressThrows" | "noEvent" | "eventThrows",
}));

// A SvelteKit request event with a controllable client address. `sveltekitCookies` forwards set-cookie headers
// to `event.cookies`, so give it a no-op cookie jar.
vi.mock("$app/server", () => ({
	getRequestEvent: () => {
		if (client.mode === "noEvent") return undefined;
		if (client.mode === "eventThrows") {
			throw new Error("getRequestEvent called outside a request");
		}
		return {
			getClientAddress: () => {
				if (client.mode === "addressThrows") {
					throw new Error("Could not determine clientAddress");
				}
				return client.ip;
			},
			cookies: { set: () => {}, get: () => undefined, delete: () => {} },
			url: new URL("http://localhost:5173/login"),
			request: new Request("http://localhost:5173/login"),
			locals: {},
		};
	},
}));

function eventMode(mode: EventMode): void {
	client.mode = mode;
}

const TOO_MANY = "Too many attempts, try again later";
const T0 = new Date("2026-01-01T00:00:00.000Z").getTime();

const ANA = {
	name: "Ana",
	email: "ana@example.com",
	password: "ana-password-123",
};
const BOB = {
	name: "Bob",
	email: "bob@example.com",
	password: "bob-password-123",
};

function resetTables(): void {
	const tables = db
		.prepare(
			"SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'",
		)
		.all() as { name: string }[];
	db.pragma("foreign_keys = OFF");
	for (const { name } of tables) db.prepare(`DELETE FROM "${name}"`).run();
	db.pragma("foreign_keys = ON");
}

async function seedUser(u: {
	name: string;
	email: string;
	password: string;
}): Promise<void> {
	await auth.api.createUser({ body: { ...u, role: "user" } });
}

function fromIp(ip: string): void {
	client.ip = ip;
}

function at(offsetMs: number): void {
	vi.setSystemTime(T0 + offsetMs);
}

/** Calls the server-side sign-in exactly the way `auth.remote.ts` does. */
function signIn(email: string, password: string): Promise<unknown> {
	return auth.api.signInEmail({
		body: { email, password, callbackURL: ORIGIN },
	});
}

async function rejection(promise: Promise<unknown>): Promise<unknown> {
	try {
		await promise;
	} catch (err) {
		return err;
	}
	throw new Error("expected sign-in to reject");
}

/** A failed sign-in that is NOT refused by the limiter (wrong credentials). */
async function expectWrongCredentials(
	email: string,
	password: string,
): Promise<void> {
	const err = await rejection(signIn(email, password));
	expect(err).toBeInstanceOf(APIError);
	if (!(err instanceof APIError)) return;
	expect(err.statusCode).not.toBe(429);
	expect(err.message).not.toBe(TOO_MANY);
}

/** A sign-in refused by the limiter with the generic 429 error. */
async function expectTooMany(email: string, password: string): Promise<void> {
	const err = await rejection(signIn(email, password));
	expect(err).toBeInstanceOf(APIError);
	if (!(err instanceof APIError)) return;
	expect(err.statusCode).toBe(429);
	expect(err.status).toBe("TOO_MANY_REQUESTS");
	expect(err.message).toBe(TOO_MANY);
}

async function expectSignedIn(email: string, password: string): Promise<void> {
	const result = (await signIn(email, password)) as {
		user?: { email?: string };
		token?: string;
	};
	expect(result.user?.email).toBe(email);
	expect(result.token).toBeTruthy();
}

async function failTimes(n: number, email: string, password = "wrong-pass-1") {
	for (let i = 0; i < n; i++) await expectWrongCredentials(email, password);
}

function httpSignIn(email: string, password: string): Promise<Response> {
	return httpSignInBody({ email, password });
}

function httpSignInBody(
	body: unknown,
	handler: (req: Request) => Promise<Response> = auth.handler,
): Promise<Response> {
	return handler(
		new Request(`${ORIGIN}/api/auth/sign-in/email`, {
			method: "POST",
			headers: {
				origin: ORIGIN,
				"content-type": "application/json",
			},
			body: JSON.stringify(body),
		}),
	);
}

/** The status of a sign-in that rejected with an APIError, or "ok" when it resolved. */
async function outcome(promise: Promise<unknown>): Promise<number | "ok"> {
	try {
		await promise;
		return "ok";
	} catch (err) {
		if (!(err instanceof APIError)) throw err;
		if (err.statusCode === 429) expect(err.message).toBe(TOO_MANY);
		return err.statusCode;
	}
}

/** A syntactically valid email of exactly `length` characters (64-char local part, dotted domain). */
function emailOfLength(length: number): string {
	const local = "a".repeat(64);
	let domain = "example.com";
	const need = length - local.length - 1;
	while (domain.length < need) {
		const room = need - domain.length - 1;
		domain = `${"b".repeat(Math.min(63, Math.max(1, room)))}.${domain}`;
	}
	const email = `${local}@${domain}`;
	expect(email).toHaveLength(length);
	return email;
}

beforeAll(async () => {
	const { runMigrations } = await getMigrations(auth.options);
	await runMigrations();
});

beforeEach(async () => {
	vi.useFakeTimers({ toFake: ["Date"] });
	at(0);
	resetTables();
	loginEmailLimiter.reset();
	loginIpLimiter.reset();
	eventMode("event");
	fromIp("203.0.113.1");
	await seedUser(ANA);
	await seedUser(BOB);
});

afterEach(() => {
	vi.useRealTimers();
});

afterAll(() => {
	db.close();
	rmSync(path.dirname(AUTH_DATABASE_URL), { recursive: true, force: true });
});

describe("criteria 1 and 5: auth.api.signInEmail is limited per email", () => {
	it("refuses the 6th attempt after 5 wrong passwords for one email, even with the correct password", async () => {
		await failTimes(5, ANA.email);
		await expectTooMany(ANA.email, ANA.password);
	});

	it("still allows the correct password after only 4 wrong ones", async () => {
		await failTimes(4, ANA.email);
		await expectSignedIn(ANA.email, ANA.password);
	});

	it("limits the email whichever IPs the failures came from", async () => {
		for (let i = 1; i <= 5; i++) {
			fromIp(`198.51.100.${i}`);
			await expectWrongCredentials(ANA.email, "wrong-pass-1");
		}
		fromIp("192.0.2.77");
		await expectTooMany(ANA.email, ANA.password);
	});

	it("keeps the email limited from a different IP", async () => {
		await failTimes(5, ANA.email);
		fromIp("192.0.2.200");
		await expectTooMany(ANA.email, ANA.password);
	});

	it("treats the email case-insensitively", async () => {
		const spellings = [
			"Ana@Example.com",
			"ANA@EXAMPLE.COM",
			"ana@example.com",
			"aNa@example.COM",
			"Ana@example.com",
		];
		for (const [i, email] of spellings.entries()) {
			fromIp(`198.51.100.${i + 1}`);
			await expectWrongCredentials(email, "wrong-pass-1");
		}
		fromIp("192.0.2.88");
		await expectTooMany(ANA.email, ANA.password);
	});

	it("does not limit another email from another IP", async () => {
		await failTimes(5, ANA.email);
		fromIp("192.0.2.9");
		await expectSignedIn(BOB.email, BOB.password);
	});

	it("keeps refusing while the window lasts", async () => {
		await failTimes(5, ANA.email);
		at(30_000);
		await expectTooMany(ANA.email, ANA.password);
		at(59_999);
		await expectTooMany(ANA.email, ANA.password);
	});
});

describe("criteria 1 and 5: auth.api.signInEmail is limited per client IP", () => {
	it("locks an IP after 5 failures across 5 different emails, even for a correct login", async () => {
		for (let i = 1; i <= 5; i++) {
			await expectWrongCredentials(
				`nobody-${i}@example.com`,
				"wrong-pass-1",
			);
		}
		await expectTooMany(BOB.email, BOB.password);
	});

	it("counts wrong passwords for real users toward the IP", async () => {
		await failTimes(3, ANA.email);
		await failTimes(2, BOB.email);
		await expectTooMany("carol@example.com", "whatever-pass-1");
	});

	it("leaves a different IP free for an email that has not failed 5 times", async () => {
		for (let i = 1; i <= 5; i++) {
			await expectWrongCredentials(
				`nobody-${i}@example.com`,
				"wrong-pass-1",
			);
		}
		fromIp("192.0.2.50");
		await expectSignedIn(BOB.email, BOB.password);
	});
});

describe("criterion 1: the limit lifts when the window passes", () => {
	it("lets the correct password in 60s after the failures", async () => {
		await failTimes(5, ANA.email);
		await expectTooMany(ANA.email, ANA.password);
		at(60_000);
		await expectSignedIn(ANA.email, ANA.password);
	});

	it("lifts an IP lock 60s after the failures", async () => {
		for (let i = 1; i <= 5; i++) {
			await expectWrongCredentials(
				`nobody-${i}@example.com`,
				"wrong-pass-1",
			);
		}
		await expectTooMany(BOB.email, BOB.password);
		at(60_000);
		await expectSignedIn(BOB.email, BOB.password);
	});

	it("is a sliding window: a lock from spread-out failures lifts as the oldest ages out", async () => {
		for (let i = 0; i < 5; i++) {
			at(i * 10_000);
			await expectWrongCredentials(ANA.email, "wrong-pass-1");
		}
		at(59_999);
		await expectTooMany(ANA.email, ANA.password);
		at(60_000);
		await expectSignedIn(ANA.email, ANA.password);
	});
});

describe("criterion 4: a successful login is not counted", () => {
	it("never limits many successful sign-ins for one email and IP", async () => {
		for (let i = 0; i < 12; i++)
			await expectSignedIn(ANA.email, ANA.password);
	});

	it("does not limit 4 failures followed by any number of successes", async () => {
		await failTimes(4, ANA.email);
		for (let i = 0; i < 8; i++)
			await expectSignedIn(ANA.email, ANA.password);
	});

	it("does not reset the count: a success after 4 failures, then one more failure, limits", async () => {
		await failTimes(4, ANA.email);
		await expectSignedIn(ANA.email, ANA.password);
		await expectWrongCredentials(ANA.email, "wrong-pass-1");
		await expectTooMany(ANA.email, ANA.password);
	});

	it("does not reset the IP count either", async () => {
		for (let i = 1; i <= 4; i++) {
			await expectWrongCredentials(
				`nobody-${i}@example.com`,
				"wrong-pass-1",
			);
		}
		await expectSignedIn(BOB.email, BOB.password);
		await expectWrongCredentials("nobody-5@example.com", "wrong-pass-1");
		await expectTooMany(BOB.email, BOB.password);
	});

	it("does not count refused (429) attempts as successes that reset anything", async () => {
		await failTimes(5, ANA.email);
		for (let i = 0; i < 3; i++)
			await expectTooMany(ANA.email, ANA.password);
		at(60_000);
		await expectSignedIn(ANA.email, ANA.password);
	});
});

describe("criterion 5: the HTTP handler is limited by the same hooks", () => {
	it("returns 429 with the generic message after 5 failed HTTP sign-ins", async () => {
		for (let i = 0; i < 5; i++) {
			const res = await httpSignIn(ANA.email, "wrong-pass-1");
			expect(res.status).toBe(401);
		}
		const res = await httpSignIn(ANA.email, ANA.password);
		expect(res.status).toBe(429);
		const body = (await res.json()) as { message?: string };
		expect(body.message).toBe(TOO_MANY);
	});

	it("shares the count between the HTTP handler and auth.api.signInEmail", async () => {
		for (let i = 0; i < 3; i++) {
			const res = await httpSignIn(ANA.email, "wrong-pass-1");
			expect(res.status).toBe(401);
		}
		await failTimes(2, ANA.email);
		const res = await httpSignIn(ANA.email, ANA.password);
		expect(res.status).toBe(429);
		await expectTooMany(ANA.email, ANA.password);
	});

	it("lets a correct HTTP sign-in through when nothing has failed", async () => {
		const res = await httpSignIn(ANA.email, ANA.password);
		expect(res.status).toBe(200);
	});
});

// Review C2: better-auth's own limiter (on by default in production, 3 sign-ins per 10s per IP with the message
// "Too many requests. Please try again later.") would refuse legitimate sign-ins before the story's limit and
// with a different message, so it must be off for `/sign-in/email`.
describe("review C2: better-auth's built-in limiter is off for sign-in", () => {
	it("disables the built-in rule for /sign-in/email in the auth config", () => {
		expect(auth.options.rateLimit?.customRules?.["/sign-in/email"]).toBe(
			false,
		);
	});

	it("with the built-in limiter enabled as in production, a 4th HTTP sign-in within 10s is not refused by better-auth", async () => {
		// Same options as production, with better-auth's limiter switched on the way NODE_ENV=production would.
		const prodLike = betterAuth({
			...auth.options,
			rateLimit: { ...auth.options.rateLimit, enabled: true },
		});
		for (let i = 0; i < 5; i++) {
			const res = await httpSignInBody(
				{ email: ANA.email, password: "wrong-pass-1" },
				prodLike.handler,
			);
			expect(res.status).toBe(401);
		}
		const res = await httpSignInBody(
			{ email: ANA.email, password: ANA.password },
			prodLike.handler,
		);
		expect(res.status).toBe(429);
		const body = (await res.json()) as { message?: string };
		expect(body.message).toBe(TOO_MANY);
	});
});

// Review C1 + T1: the limit is reserved atomically before the password is checked, so parallel attempts cannot
// all pass a stale "not limited yet" check.
describe("review C1: parallel sign-ins cannot exceed the limit", () => {
	it("lets at most 5 of 10 parallel wrong-password sign-ins for one email and IP reach the password check", async () => {
		const results = await Promise.all(
			Array.from({ length: 10 }, () =>
				outcome(signIn(ANA.email, "wrong-pass-1")),
			),
		);
		const tooMany = results.filter((r) => r === 429).length;
		const checked = results.filter((r) => r !== 429);
		expect(checked.length).toBeLessThanOrEqual(5);
		expect(checked.every((r) => r === 401)).toBe(true);
		expect(tooMany).toBe(10 - checked.length);
		await expectTooMany(ANA.email, ANA.password);
	});

	it("lets at most 5 of 10 parallel sign-ins from one IP across 10 emails through", async () => {
		const results = await Promise.all(
			Array.from({ length: 10 }, (_, i) =>
				outcome(signIn(`nobody-${i}@example.com`, "wrong-pass-1")),
			),
		);
		expect(results.filter((r) => r !== 429).length).toBeLessThanOrEqual(5);
		await expectTooMany(BOB.email, BOB.password);
	});

	it("does not leave the email or IP limited after parallel successful sign-ins", async () => {
		const results = await Promise.allSettled(
			Array.from({ length: 10 }, () => signIn(ANA.email, ANA.password)),
		);
		expect(results.some((r) => r.status === "fulfilled")).toBe(true);
		expect(loginEmailLimiter.isLimited("email:ana@example.com")).toBe(
			false,
		);
		expect(loginIpLimiter.isLimited("ip:203.0.113.1")).toBe(false);
		// Every success released its reservation: the full budget of 4 failures plus a success remains.
		await failTimes(4, ANA.email);
		await expectSignedIn(ANA.email, ANA.password);
	});
});

// Review C3: the email key is bounded. An over-long (321+ chars) or blank email adds no `email:` key, so a
// flood of huge emails can neither lock that email from elsewhere nor bloat the email map. Only the IP counts.
describe("review C3: the email key is bounded", () => {
	it.each([
		["a 321-character email", () => emailOfLength(321)],
		["a 1000-character email", () => `${"x".repeat(990)}@ex.com`],
		["an empty email", () => ""],
		["a whitespace-only email", () => "   \t  "],
	])("does not key %s", async (_name, makeEmail) => {
		const email = makeEmail();
		for (let i = 0; i < 5; i++) {
			const status = await outcome(signIn(email, "wrong-pass-1"));
			expect(status).not.toBe(429);
			expect(status).not.toBe("ok");
		}
		expect(loginEmailLimiter.size()).toBe(0);
		// IP A is locked by its own failures...
		expect(await outcome(signIn(email, "wrong-pass-1"))).toBe(429);
		// ...but the email itself is not, so IP B is not refused.
		fromIp("192.0.2.123");
		const fromB = await outcome(signIn(email, "wrong-pass-1"));
		expect(fromB).not.toBe(429);
	});

	it("still keys a 320-character email", async () => {
		const email = emailOfLength(320);
		for (let i = 1; i <= 5; i++) {
			fromIp(`198.51.100.${i}`);
			expect(await outcome(signIn(email, "wrong-pass-1"))).not.toBe(429);
		}
		expect(loginEmailLimiter.size()).toBe(1);
		fromIp("192.0.2.124");
		expect(await outcome(signIn(email, "wrong-pass-1"))).toBe(429);
	});
});

// Review C4: inside a request the client IP must be known; failing to read it must not silently drop the IP
// limit. Outside a request (scripts, tests) there is no IP, and the email key alone still applies.
describe("review C4: fail closed when the client IP cannot be read", () => {
	it("rejects a sign-in when the request event's getClientAddress throws, even with the correct password", async () => {
		eventMode("addressThrows");
		await expect(signIn(ANA.email, ANA.password)).rejects.toBeDefined();
	});

	it("rejects an HTTP sign-in with a non-200 when getClientAddress throws", async () => {
		eventMode("addressThrows");
		const res = await httpSignIn(ANA.email, ANA.password).catch(
			() => undefined,
		);
		expect(res?.status ?? 500).not.toBe(200);
	});

	it.each([
		["returns undefined", "noEvent"],
		["throws", "eventThrows"],
	] as const)(
		"when getRequestEvent %s, uses only the email key and still limits the email",
		async (_name, mode) => {
			eventMode(mode);
			await failTimes(5, ANA.email);
			expect(loginIpLimiter.size()).toBe(0);
			expect(loginEmailLimiter.isLimited("email:ana@example.com")).toBe(
				true,
			);
			await expectTooMany(ANA.email, ANA.password);
		},
	);

	it("when there is no request event, another email is not limited", async () => {
		eventMode("noEvent");
		await failTimes(5, ANA.email);
		await expectSignedIn(BOB.email, BOB.password);
	});
});

// Review T3: the after hook counts only `/sign-in/email` failures. APIErrors from other endpoints from the same
// IP must not lock sign-in.
describe("review T3: failures on other endpoints do not count", () => {
	it("does not limit sign-in after 6 APIError failures on another endpoint from one IP", async () => {
		for (let i = 0; i < 6; i++) {
			const err = await rejection(
				auth.api.changePassword({
					headers: new Headers(),
					body: {
						currentPassword: "wrong-pass-1",
						newPassword: "new-password-123",
					},
				}),
			);
			expect(err).toBeInstanceOf(APIError);
		}
		expect(loginIpLimiter.isLimited("ip:203.0.113.1")).toBe(false);
		await expectSignedIn(BOB.email, BOB.password);
	});
});

// Review T4: key normalisation edge cases.
describe("review T4: key edge cases", () => {
	it("counts a padded email as the trimmed, lowercased email", async () => {
		const spellings = [
			"  ana@example.com  ",
			"\tana@example.com",
			"ANA@example.com  ",
			"  Ana@Example.com",
			"ana@example.com",
		];
		for (const [i, email] of spellings.entries()) {
			fromIp(`198.51.100.${i + 1}`);
			expect(await outcome(signIn(email, "wrong-pass-1"))).not.toBe(429);
		}
		fromIp("192.0.2.99");
		await expectTooMany(ANA.email, ANA.password);
	});

	it.each([
		["a missing email", { password: "wrong-pass-1" }],
		["a numeric email", { email: 42, password: "wrong-pass-1" }],
		["an object email", { email: { a: 1 }, password: "wrong-pass-1" }],
		["a null email", { email: null, password: "wrong-pass-1" }],
	])(
		"still IP-limits HTTP sign-ins with %s: the 6th is 429",
		async (_name, body) => {
			for (let i = 0; i < 5; i++) {
				const res = await httpSignInBody(body);
				expect(res.status).not.toBe(429);
				expect(res.status).not.toBe(200);
			}
			const res = await httpSignInBody(body);
			expect(res.status).toBe(429);
			const json = (await res.json()) as { message?: string };
			expect(json.message).toBe(TOO_MANY);
			expect(json.message).toBe(RATE_LIMIT_MESSAGE);
		},
	);
});
