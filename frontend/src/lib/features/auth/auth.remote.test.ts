import {
	createApiKey,
	createUser,
	deleteApiKey,
	deleteUser,
	getApiKeys,
	install,
	listUsers,
	login,
	logout,
} from "#lib/features/auth/auth.remote.ts";
import type { UserRole } from "#lib/features/auth/permissions.ts";
import {
	createUserSchema,
	installSchema,
	userLoginSchema,
} from "#lib/features/auth/schemas.ts";
import { PAGE_SIZE } from "#lib/features/common/constants.ts";
import { isHttpError, isRedirect, isValidationError } from "@sveltejs/kit";
import { APIError } from "better-auth";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { z } from "zod";

// Remote functions in `auth.remote.ts`. `$app/server` is mocked so that `form`, `query` and `command` return
// the inner handler together with its schema; the handlers then run against a mocked `auth.api` and a
// controllable request event. `error`, `invalid` and `redirect` are the real ones from @sveltejs/kit, so the
// tests assert on what they throw.

// The origin of the current request, which is not the first allowed one (story 181).
const CURRENT_ORIGIN = "https://lang3s.example.com";

/** The parts of `#lib/server/rate-limit.ts` these tests use (story 025-auth-rate-limits). */
type RateLimitModule = {
	installLimiter?: { reset(): void; isLimited(key: string): boolean };
	loginEmailLimiter?: { reset(): void };
	loginIpLimiter?: { reset(): void };
	RATE_LIMIT_MESSAGE?: string;
};

const mocks = vi.hoisted(() => {
	const client = { ip: "203.0.113.10" };
	return {
		client,
		rateLimit: { module: undefined as RateLimitModule | undefined },
		event: {
			locals: { user: null, session: null } as {
				user: unknown;
				session: unknown;
			},
			request: { headers: new Headers() },
			getClientAddress: () => client.ip,
		},
		api: {
			signOut: vi.fn(),
			signInEmail: vi.fn(),
			listApiKeys: vi.fn(),
			deleteApiKey: vi.fn(),
			createApiKey: vi.fn(),
			listUsers: vi.fn(),
			createUser: vi.fn(),
			removeUser: vi.fn(),
		},
		installAdmin: vi.fn(),
	};
});

vi.mock("$app/env/private", () => ({ ORIGIN: "http://localhost:5173" }));

// SvelteKit's remote-module loader requires each export to carry `__.type`.
vi.mock("$app/server", () => {
	const wrap = (type: string) => (a: unknown, b?: unknown) =>
		b === undefined
			? { __: { type }, fn: a }
			: { __: { type }, schema: a, fn: b };
	return {
		form: wrap("form"),
		query: wrap("query"),
		command: wrap("command"),
		getRequestEvent: () => mocks.event,
	};
});

vi.mock("#lib/server/auth.ts", () => ({
	auth: { api: mocks.api },
	currentOrigin: () => "https://lang3s.example.com",
}));

vi.mock("#lib/server/install.ts", () => ({
	installAdmin: mocks.installAdmin,
}));

// The REAL rate limiter, captured so each test can reset the singletons. It is not imported directly because
// this file must not import src/lib/server at runtime (dependency-cruiser `no-server-code-in-client`).
vi.mock("#lib/server/rate-limit.ts", async (importOriginal) => {
	const actual = await importOriginal<RateLimitModule>();
	mocks.rateLimit.module = actual;
	return actual;
});

type Remote = {
	__: { type: string };
	schema?: z.ZodType;
	fn: (input?: unknown, issue?: unknown) => Promise<unknown>;
};

function remote(r: unknown): Remote {
	return r as Remote;
}

/** Mimics the `issue` proxy SvelteKit passes to form handlers: `issue.field(msg)` builds a field issue. */
function issueProxy(): unknown {
	return new Proxy((message: string) => ({ message, path: [] }), {
		get: (_target, prop) => (message: string) => ({
			message,
			path: [prop],
		}),
	});
}

async function caught(promise: Promise<unknown>): Promise<unknown> {
	try {
		await promise;
	} catch (err) {
		return err;
	}
	throw new Error("expected the remote function to throw");
}

async function expectHttpError(
	promise: Promise<unknown>,
	status: number,
	message: string,
): Promise<void> {
	const err = await caught(promise);
	expect(isHttpError(err)).toBe(true);
	if (!isHttpError(err)) return;
	expect(err.status).toBe(status);
	expect(err.body.message).toBe(message);
}

async function expectRedirect(
	promise: Promise<unknown>,
	status: number,
	location: string,
): Promise<void> {
	const err = await caught(promise);
	expect(isRedirect(err)).toBe(true);
	if (!isRedirect(err)) return;
	expect(err.status).toBe(status);
	expect(err.location).toBe(location);
}

async function expectInvalid(
	promise: Promise<unknown>,
	issues: unknown[],
): Promise<void> {
	const err = await caught(promise);
	expect(isValidationError(err)).toBe(true);
	if (!isValidationError(err)) return;
	expect(err.issues).toEqual(issues);
}

function signedInAs(role: UserRole, id = "user-1"): Headers {
	const headers = new Headers({ cookie: `session=${id}` });
	mocks.event.locals = {
		user: { id, role, name: "Someone", email: "someone@example.com" },
		session: { id: `session-${id}` },
	};
	mocks.event.request = { headers };
	return headers;
}

function signedOut(): void {
	mocks.event.locals = { user: null, session: null };
	mocks.event.request = { headers: new Headers() };
}

const apiError = () =>
	new APIError("BAD_REQUEST", { message: "better-auth said no" });

// Story 026-generic-client-errors, criteria 2, 3 and 6: a better-auth APIError's message may carry internal
// details, so it must never reach `invalid()`. These errors carry a secret-looking message that must not appear
// in the issues.
const SECRET = "db password=sk_live_SECRET123";
const secretApiError = (
	status: ConstructorParameters<typeof APIError>[0] = "BAD_REQUEST",
	code = "SOME_INTERNAL_FAILURE",
) => new APIError(status, { code, message: `boom: ${SECRET}` });

/** Asserts a form-level invalid with exactly `message` that leaks nothing of `SECRET`. */
async function expectGenericInvalid(
	promise: Promise<unknown>,
	message: string,
): Promise<void> {
	const err = await caught(promise);
	expect(isValidationError(err)).toBe(true);
	if (!isValidationError(err)) return;
	expect(err.issues).toEqual([{ message }]);
	const text = JSON.stringify(err.issues);
	expect(text).not.toContain(SECRET);
	expect(text).not.toContain("sk_live");
	expect(text).not.toContain("boom");
	expect(text).not.toContain("said no");
}

/** The issues `invalid()` threw, or fails the test. */
async function invalidIssues(promise: Promise<unknown>): Promise<unknown> {
	const err = await caught(promise);
	expect(isValidationError(err)).toBe(true);
	return isValidationError(err) ? err.issues : undefined;
}

beforeEach(() => {
	signedOut();
	mocks.client.ip = "203.0.113.10";
	mocks.rateLimit.module?.installLimiter?.reset();
	mocks.rateLimit.module?.loginEmailLimiter?.reset();
	mocks.rateLimit.module?.loginIpLimiter?.reset();
});

afterEach(() => {
	vi.resetAllMocks();
});

describe("authentication guard", () => {
	it("rejects with 401 when there is a user but no session", async () => {
		signedInAs("admin");
		mocks.event.locals.session = null;
		await expectHttpError(remote(logout).fn(), 401, "Unauthorized");
		expect(mocks.api.signOut).not.toHaveBeenCalled();
	});

	it("rejects with 401 when there is a session but no user", async () => {
		signedInAs("admin");
		mocks.event.locals.user = null;
		await expectHttpError(remote(logout).fn(), 401, "Unauthorized");
		expect(mocks.api.signOut).not.toHaveBeenCalled();
	});
});

describe("logout", () => {
	it("is a command with no schema", () => {
		expect(remote(logout).schema).toBeUndefined();
	});

	it("rejects with 401 when signed out", async () => {
		await expectHttpError(remote(logout).fn(), 401, "Unauthorized");
		expect(mocks.api.signOut).not.toHaveBeenCalled();
	});

	it("signs out with the request headers and a callback to the current origin", async () => {
		const headers = signedInAs("user");
		mocks.api.signOut.mockResolvedValue({ success: true });

		await expect(remote(logout).fn()).resolves.toBeUndefined();

		expect(mocks.api.signOut).toHaveBeenCalledTimes(1);
		expect(mocks.api.signOut).toHaveBeenCalledWith({
			headers,
			body: { callbackURL: CURRENT_ORIGIN },
		});
	});
});

describe("login", () => {
	const input = { email: "ana@example.com", password: "ana-password-1" };

	it("validates input with the login schema", () => {
		expect(remote(login).schema).toBe(userLoginSchema);
	});

	it("signs in with the credentials and a callback to the current origin, then redirects 303 to /", async () => {
		mocks.api.signInEmail.mockResolvedValue({});

		await expectRedirect(remote(login).fn(input), 303, "/");

		expect(mocks.api.signInEmail).toHaveBeenCalledTimes(1);
		expect(mocks.api.signInEmail).toHaveBeenCalledWith({
			body: { ...input, callbackURL: CURRENT_ORIGIN },
		});
	});

	it("maps INVALID_EMAIL_OR_PASSWORD to a fixed message, not the APIError's message (story 026, criterion 2)", async () => {
		mocks.api.signInEmail.mockRejectedValue(
			secretApiError("UNAUTHORIZED", "INVALID_EMAIL_OR_PASSWORD"),
		);
		await expectGenericInvalid(
			remote(login).fn(input),
			"Invalid email or password",
		);
	});

	it("falls back to a generic message for any other APIError (story 026, criterion 2)", async () => {
		mocks.api.signInEmail.mockRejectedValue(secretApiError());
		await expectGenericInvalid(remote(login).fn(input), "Sign-in failed");
	});

	it("falls back to the generic message for an APIError without a code (story 026, criterion 2)", async () => {
		mocks.api.signInEmail.mockRejectedValue(apiError());
		await expectGenericInvalid(remote(login).fn(input), "Sign-in failed");
	});

	it("maps a 429 APIError to RATE_LIMIT_MESSAGE whatever its message says (story 026, criterion 2)", async () => {
		mocks.api.signInEmail.mockRejectedValue(
			secretApiError("TOO_MANY_REQUESTS", "TOO_MANY_REQUESTS"),
		);
		await expectGenericInvalid(
			remote(login).fn(input),
			"Too many attempts, try again later",
		);
		expect(mocks.rateLimit.module?.RATE_LIMIT_MESSAGE).toBe(
			"Too many attempts, try again later",
		);
	});

	it("maps an APIError built with the numeric status 429 to RATE_LIMIT_MESSAGE (story 026, criterion 2)", async () => {
		const err = new APIError(429, { message: `boom: ${SECRET}` });
		// Precondition: better-call keeps the numeric status as given and sets statusCode 429.
		expect(err.status).toBe(429);
		expect(err.statusCode).toBe(429);
		mocks.api.signInEmail.mockRejectedValue(err);
		await expectGenericInvalid(
			remote(login).fn(input),
			"Too many attempts, try again later",
		);
	});

	it("falls back to the generic message for an APIError with no body at all (story 026, criterion 2)", async () => {
		const err = new APIError("BAD_REQUEST");
		expect(err.body).toBeUndefined();
		mocks.api.signInEmail.mockRejectedValue(err);
		await expectGenericInvalid(remote(login).fn(input), "Sign-in failed");
	});

	it.each(["toString", "constructor", "__proto__", "hasOwnProperty"])(
		"falls back to the fixed generic string for an APIError with the code %s (story 026, criterion 2)",
		async (code) => {
			mocks.api.signInEmail.mockRejectedValue(
				secretApiError(undefined, code),
			);
			const issues = await invalidIssues(remote(login).fn(input));
			expect(issues).toEqual([{ message: "Sign-in failed" }]);
			expect(Array.isArray(issues)).toBe(true);
			if (!Array.isArray(issues)) return;
			expect(typeof (issues[0] as { message: unknown }).message).toBe(
				"string",
			);
		},
	);

	it("rethrows an error that is not an APIError", async () => {
		const boom = new Error("database down");
		mocks.api.signInEmail.mockRejectedValue(boom);
		await expect(remote(login).fn(input)).rejects.toBe(boom);
	});
});

describe("install", () => {
	const input = {
		email: "admin@example.com",
		password: "admin-password-123",
		name: "Admin",
		passphrase: "correct-horse-battery-staple",
	};

	it("validates input with the install schema", () => {
		expect(remote(install).schema).toBe(installSchema);
	});

	it("calls installAdmin with the input and redirects 303 to / on success", async () => {
		mocks.installAdmin.mockResolvedValue({ ok: true });

		await expectRedirect(remote(install).fn(input, issueProxy()), 303, "/");

		expect(mocks.installAdmin).toHaveBeenCalledTimes(1);
		expect(mocks.installAdmin).toHaveBeenCalledWith(input);
	});

	it("reports a passphrase failure as an issue on the passphrase field", async () => {
		mocks.installAdmin.mockResolvedValue({
			ok: false,
			field: "passphrase",
			message: "Invalid admin passphrase",
		});

		await expectInvalid(remote(install).fn(input, issueProxy()), [
			{ message: "Invalid admin passphrase", path: ["passphrase"] },
		]);
	});

	it("reports any other failure as a form-level issue", async () => {
		mocks.installAdmin.mockResolvedValue({
			ok: false,
			message: "Already installed",
		});

		await expectInvalid(remote(install).fn(input, issueProxy()), [
			{ message: "Already installed" },
		]);
	});
});

// Story 025-auth-rate-limits. The sign-in limit itself is enforced by better-auth hooks in `auth.ts`
// (auth-rate-limit.test.ts); here `login` must surface the hook's 429 APIError as a generic form error.
describe("login: rate limited (criterion 1)", () => {
	const input = { email: "ana@example.com", password: "ana-password-1" };

	it("surfaces the 429 APIError as a form-level invalid with the generic message and does not redirect", async () => {
		mocks.api.signInEmail.mockRejectedValue(
			new APIError("TOO_MANY_REQUESTS", {
				message: "Too many attempts, try again later",
			}),
		);
		const err = await caught(remote(login).fn(input));
		expect(isRedirect(err)).toBe(false);
		expect(isValidationError(err)).toBe(true);
		if (!isValidationError(err)) return;
		expect(err.issues).toEqual([
			{ message: "Too many attempts, try again later" },
		]);
	});
});

// Story 025-auth-rate-limits, criteria 2 and 6: `install` refuses a client IP after 5 wrong passphrases in a
// minute, before calling `installAdmin`, using the real `installLimiter` keyed by `ip:<client ip>`.
describe("install: rate limited (criterion 2)", () => {
	const TOO_MANY = "Too many attempts, try again later";
	const T0 = new Date("2026-01-01T00:00:00.000Z").getTime();
	const input = {
		email: "admin@example.com",
		password: "admin-password-123",
		name: "Admin",
		passphrase: "not-the-passphrase",
	};
	const wrongPassphrase = {
		ok: false,
		field: "passphrase",
		message: "Invalid admin passphrase",
	} as const;

	function at(offsetMs: number): void {
		vi.setSystemTime(T0 + offsetMs);
	}

	async function failPassphrase(n: number): Promise<void> {
		mocks.installAdmin.mockResolvedValue(wrongPassphrase);
		for (let i = 0; i < n; i++) {
			await expectInvalid(remote(install).fn(input, issueProxy()), [
				{ message: "Invalid admin passphrase", path: ["passphrase"] },
			]);
		}
	}

	async function expectTooMany(): Promise<void> {
		await expectInvalid(remote(install).fn(input, issueProxy()), [
			{ message: TOO_MANY },
		]);
	}

	beforeEach(() => {
		vi.useFakeTimers({ toFake: ["Date"] });
		at(0);
	});

	afterEach(() => {
		vi.useRealTimers();
	});

	it("refuses the 6th attempt from one IP without calling installAdmin, even if it would succeed", async () => {
		await failPassphrase(5);
		expect(mocks.installAdmin).toHaveBeenCalledTimes(5);

		mocks.installAdmin.mockResolvedValue({ ok: true });
		await expectTooMany();
		expect(mocks.installAdmin).toHaveBeenCalledTimes(5);
	});

	it("allows a 5th attempt after 4 wrong passphrases", async () => {
		await failPassphrase(4);
		mocks.installAdmin.mockResolvedValue({ ok: true });
		await expectRedirect(remote(install).fn(input, issueProxy()), 303, "/");
		expect(mocks.installAdmin).toHaveBeenCalledTimes(5);
	});

	it("keeps refusing while the window lasts", async () => {
		await failPassphrase(5);
		at(59_999);
		await expectTooMany();
		expect(mocks.installAdmin).toHaveBeenCalledTimes(5);
	});

	it("does not affect a different IP", async () => {
		await failPassphrase(5);
		mocks.client.ip = "198.51.100.7";
		mocks.installAdmin.mockResolvedValue({ ok: true });
		await expectRedirect(remote(install).fn(input, issueProxy()), 303, "/");
		expect(mocks.installAdmin).toHaveBeenCalledTimes(6);
	});

	it("allows the IP again once the window has passed", async () => {
		await failPassphrase(5);
		await expectTooMany();
		at(60_000);
		mocks.installAdmin.mockResolvedValue({ ok: true });
		await expectRedirect(remote(install).fn(input, issueProxy()), 303, "/");
		expect(mocks.installAdmin).toHaveBeenCalledTimes(6);
	});

	it("does not count failures that are not about the passphrase", async () => {
		mocks.installAdmin.mockResolvedValue({
			ok: false,
			message: "Already installed",
		});
		for (let i = 0; i < 8; i++) {
			await expectInvalid(remote(install).fn(input, issueProxy()), [
				{ message: "Already installed" },
			]);
		}
		expect(mocks.installAdmin).toHaveBeenCalledTimes(8);
		await failPassphrase(4);
		mocks.installAdmin.mockResolvedValue({ ok: true });
		await expectRedirect(remote(install).fn(input, issueProxy()), 303, "/");
	});

	it("does not count successful installs", async () => {
		mocks.installAdmin.mockResolvedValue({ ok: true });
		for (let i = 0; i < 8; i++) {
			await expectRedirect(
				remote(install).fn(input, issueProxy()),
				303,
				"/",
			);
		}
		await failPassphrase(4);
		mocks.installAdmin.mockResolvedValue({ ok: true });
		await expectRedirect(remote(install).fn(input, issueProxy()), 303, "/");
		expect(mocks.installAdmin).toHaveBeenCalledTimes(13);
	});

	it("does not reset the count on a success", async () => {
		await failPassphrase(4);
		mocks.installAdmin.mockResolvedValue({ ok: true });
		await expectRedirect(remote(install).fn(input, issueProxy()), 303, "/");
		await failPassphrase(1);
		await expectTooMany();
		expect(mocks.installAdmin).toHaveBeenCalledTimes(6);
	});

	it("refuses with the shared RATE_LIMIT_MESSAGE", async () => {
		expect(mocks.rateLimit.module?.RATE_LIMIT_MESSAGE).toBe(TOO_MANY);
	});

	// Review C1 + T1: a slot is reserved before `installAdmin` runs, so parallel attempts cannot all pass a stale
	// check. `installAdmin` is held on a deferred promise so the calls really overlap.
	describe("concurrency (review C1)", () => {
		type Result =
			{ ok: true } | { ok: false; field?: string; message: string };

		function deferred(): {
			promise: Promise<Result>;
			resolve: (r: Result) => void;
			reject: (e: unknown) => void;
		} {
			let resolve!: (r: Result) => void;
			let reject!: (e: unknown) => void;
			const promise = new Promise<Result>((res, rej) => {
				resolve = res;
				reject = rej;
			});
			return { promise, resolve, reject };
		}

		/** Lets every started `install` call run up to its `await installAdmin(...)`. */
		const settle = () => new Promise((r) => setTimeout(r, 0));

		function startInstalls(n: number): Promise<unknown>[] {
			return Array.from({ length: n }, () =>
				remote(install)
					.fn(input, issueProxy())
					.then(
						(v) => v,
						(e: unknown) => e,
					),
			);
		}

		function isTooMany(e: unknown): boolean {
			return (
				isValidationError(e) &&
				e.issues.length === 1 &&
				(e.issues[0] as { message?: string }).message === TOO_MANY
			);
		}

		it("lets at most 5 of 10 parallel wrong-passphrase installs from one IP call installAdmin", async () => {
			const gate = deferred();
			mocks.installAdmin.mockImplementation(() => gate.promise);
			const pending = startInstalls(10);
			await settle();
			expect(mocks.installAdmin.mock.calls.length).toBeLessThanOrEqual(5);

			gate.resolve(wrongPassphrase);
			const results = await Promise.all(pending);
			expect(mocks.installAdmin.mock.calls.length).toBeLessThanOrEqual(5);
			const refused = results.filter(isTooMany).length;
			expect(refused).toBe(10 - mocks.installAdmin.mock.calls.length);

			await expectTooMany();
			expect(mocks.installAdmin.mock.calls.length).toBeLessThanOrEqual(5);
		});

		it("counts an in-flight attempt: with 5 pending, a 6th is refused without calling installAdmin", async () => {
			const gate = deferred();
			mocks.installAdmin.mockImplementation(() => gate.promise);
			const pending = startInstalls(5);
			await settle();
			expect(mocks.installAdmin).toHaveBeenCalledTimes(5);

			const [sixth] = startInstalls(1);
			await settle();
			expect(mocks.installAdmin).toHaveBeenCalledTimes(5);

			gate.resolve(wrongPassphrase);
			await Promise.all(pending);
			expect(isTooMany(await sixth)).toBe(true);
			expect(mocks.installAdmin).toHaveBeenCalledTimes(5);
		});

		it.each([
			["a successful install", { ok: true } as Result],
			[
				"a failure that is not about the passphrase",
				{ ok: false, message: "Already installed" } as Result,
			],
		])("releases the reservation of %s", async (_name, result) => {
			const gate = deferred();
			mocks.installAdmin.mockImplementation(() => gate.promise);
			const pending = startInstalls(5);
			await settle();
			gate.resolve(result);
			await Promise.all(pending);

			expect(
				mocks.rateLimit.module?.installLimiter?.isLimited(
					"ip:203.0.113.10",
				),
			).toBe(false);
			// None of the 5 counted: 4 wrong passphrases and then a success are still allowed.
			await failPassphrase(4);
			mocks.installAdmin.mockResolvedValue({ ok: true });
			await expectRedirect(
				remote(install).fn(input, issueProxy()),
				303,
				"/",
			);
		});

		it("releases the reservation when installAdmin throws, and rethrows the error", async () => {
			const gate = deferred();
			mocks.installAdmin.mockImplementation(() => gate.promise);
			const pending = startInstalls(5);
			await settle();
			const boom = new Error("database is locked");
			gate.reject(boom);
			const results = await Promise.all(pending);
			expect(results.every((e) => e === boom)).toBe(true);

			expect(
				mocks.rateLimit.module?.installLimiter?.isLimited(
					"ip:203.0.113.10",
				),
			).toBe(false);
			await failPassphrase(4);
			mocks.installAdmin.mockResolvedValue({ ok: true });
			await expectRedirect(
				remote(install).fn(input, issueProxy()),
				303,
				"/",
			);
		});

		it("keeps the reservation of a wrong passphrase", async () => {
			const gate = deferred();
			mocks.installAdmin.mockImplementation(() => gate.promise);
			const pending = startInstalls(5);
			await settle();
			gate.resolve(wrongPassphrase);
			await Promise.all(pending);
			await expectTooMany();
			expect(mocks.installAdmin).toHaveBeenCalledTimes(5);
		});
	});
});

describe("getApiKeys", () => {
	const keys = {
		total: 2,
		apiKeys: [
			{
				id: "k1",
				name: "ci",
				createdAt: new Date("2026-01-01T00:00:00Z"),
				key: "secret-1",
				userId: "user-1",
				prefix: "lang3s-api-key-",
			},
			{
				id: "k2",
				name: "local",
				createdAt: new Date("2026-02-01T00:00:00Z"),
				key: "secret-2",
				userId: "user-1",
				prefix: "lang3s-api-key-",
			},
		],
	};

	it("accepts an optional numeric offset", () => {
		const schema = remote(getApiKeys).schema;
		expect(schema?.safeParse({}).success).toBe(true);
		expect(schema?.safeParse({ offset: 20 }).success).toBe(true);
		expect(schema?.safeParse({ offset: "20" }).success).toBe(false);
	});

	it("rejects with 401 when signed out", async () => {
		await expectHttpError(remote(getApiKeys).fn({}), 401, "Unauthorized");
		expect(mocks.api.listApiKeys).not.toHaveBeenCalled();
	});

	it("lists the first page from offset 0 by default", async () => {
		const headers = signedInAs("user");
		mocks.api.listApiKeys.mockResolvedValue(keys);

		await remote(getApiKeys).fn({});

		expect(mocks.api.listApiKeys).toHaveBeenCalledWith({
			headers,
			query: { offset: 0, limit: PAGE_SIZE },
		});
	});

	it("passes the requested offset", async () => {
		const headers = signedInAs("user");
		mocks.api.listApiKeys.mockResolvedValue(keys);

		await remote(getApiKeys).fn({ offset: 40 });

		expect(mocks.api.listApiKeys).toHaveBeenCalledWith({
			headers,
			query: { offset: 40, limit: PAGE_SIZE },
		});
	});

	it("returns the total and only the id, name and createdAt of each key", async () => {
		signedInAs("user");
		mocks.api.listApiKeys.mockResolvedValue(keys);

		await expect(remote(getApiKeys).fn({})).resolves.toEqual({
			total: 2,
			keys: [
				{ id: "k1", name: "ci", createdAt: keys.apiKeys[0].createdAt },
				{
					id: "k2",
					name: "local",
					createdAt: keys.apiKeys[1].createdAt,
				},
			],
		});
	});
});

describe("deleteApiKey", () => {
	it("requires a non-empty id", () => {
		const schema = remote(deleteApiKey).schema;
		expect(schema?.safeParse({ id: "k1" }).success).toBe(true);
		expect(schema?.safeParse({ id: "" }).success).toBe(false);
		expect(schema?.safeParse({}).success).toBe(false);
	});

	it("rejects with 401 when signed out", async () => {
		await expectHttpError(
			remote(deleteApiKey).fn({ id: "k1" }),
			401,
			"Unauthorized",
		);
		expect(mocks.api.deleteApiKey).not.toHaveBeenCalled();
	});

	it("rejects with 403 when the role lacks apiKey:delete", async () => {
		signedInAs("analyst");
		await expectHttpError(
			remote(deleteApiKey).fn({ id: "k1" }),
			403,
			"Forbidden",
		);
		expect(mocks.api.deleteApiKey).not.toHaveBeenCalled();
	});

	it.each(["admin", "modeller", "dataLoader"] as const)(
		"deletes the key for a %s and returns success",
		async (role) => {
			const headers = signedInAs(role);
			mocks.api.deleteApiKey.mockResolvedValue({
				success: true,
				extra: "x",
			});

			await expect(
				remote(deleteApiKey).fn({ id: "k1" }),
			).resolves.toEqual({ success: true });

			expect(mocks.api.deleteApiKey).toHaveBeenCalledWith({
				headers,
				body: { keyId: "k1" },
			});
		},
	);

	it("passes through an unsuccessful delete", async () => {
		signedInAs("admin");
		mocks.api.deleteApiKey.mockResolvedValue({ success: false });
		await expect(remote(deleteApiKey).fn({ id: "k1" })).resolves.toEqual({
			success: false,
		});
	});

	it.each([
		["with a secret-looking message", secretApiError],
		["without a code", apiError],
	])(
		"turns an APIError %s into a fixed invalid message (story 026, criterion 2)",
		async (_label, make) => {
			signedInAs("admin");
			mocks.api.deleteApiKey.mockRejectedValue(make());
			await expectGenericInvalid(
				remote(deleteApiKey).fn({ id: "k1" }),
				"Could not delete API key",
			);
		},
	);

	it("turns an APIError with no body into the fixed invalid message (story 026, criterion 2)", async () => {
		signedInAs("admin");
		const err = new APIError("BAD_REQUEST");
		expect(err.body).toBeUndefined();
		mocks.api.deleteApiKey.mockRejectedValue(err);
		await expectGenericInvalid(
			remote(deleteApiKey).fn({ id: "k1" }),
			"Could not delete API key",
		);
	});

	it("rethrows an error that is not an APIError", async () => {
		signedInAs("admin");
		const boom = new Error("database down");
		mocks.api.deleteApiKey.mockRejectedValue(boom);
		await expect(remote(deleteApiKey).fn({ id: "k1" })).rejects.toBe(boom);
	});
});

describe("createApiKey", () => {
	const created = {
		id: "k1",
		name: "ci",
		createdAt: new Date("2026-01-01T00:00:00Z"),
		key: "lang3s-api-key-abc",
		userId: "user-1",
		prefix: "lang3s-api-key-",
	};

	it("requires a name of 1 to 64 characters", () => {
		const schema = remote(createApiKey).schema;
		expect(schema?.safeParse({ name: "a" }).success).toBe(true);
		expect(schema?.safeParse({ name: "a".repeat(64) }).success).toBe(true);
		expect(schema?.safeParse({ name: "" }).success).toBe(false);
		expect(schema?.safeParse({ name: "a".repeat(65) }).success).toBe(false);
		expect(schema?.safeParse({}).success).toBe(false);
	});

	it("rejects with 401 when signed out", async () => {
		await expectHttpError(
			remote(createApiKey).fn({ name: "ci" }),
			401,
			"Unauthorized",
		);
		expect(mocks.api.createApiKey).not.toHaveBeenCalled();
	});

	it.each(["user", "analyst"] as const)(
		"rejects with 403 for a %s, who lacks apiKey:create",
		async (role) => {
			signedInAs(role);
			await expectHttpError(
				remote(createApiKey).fn({ name: "ci" }),
				403,
				"Forbidden",
			);
			expect(mocks.api.createApiKey).not.toHaveBeenCalled();
		},
	);

	it("creates the key with the request headers and returns id, name, createdAt and key", async () => {
		const headers = signedInAs("modeller");
		mocks.api.createApiKey.mockResolvedValue(created);

		await expect(remote(createApiKey).fn({ name: "ci" })).resolves.toEqual({
			id: "k1",
			name: "ci",
			createdAt: created.createdAt,
			key: "lang3s-api-key-abc",
		});

		expect(mocks.api.createApiKey).toHaveBeenCalledWith({
			headers,
			body: { name: "ci" },
		});
	});

	it.each([
		["with a secret-looking message", secretApiError],
		["without a code", apiError],
	])(
		"turns an APIError %s into a fixed invalid message (story 026, criterion 2)",
		async (_label, make) => {
			signedInAs("admin");
			mocks.api.createApiKey.mockRejectedValue(make());
			await expectGenericInvalid(
				remote(createApiKey).fn({ name: "ci" }),
				"Could not create API key",
			);
		},
	);

	it("rethrows an error that is not an APIError", async () => {
		signedInAs("admin");
		const boom = new Error("database down");
		mocks.api.createApiKey.mockRejectedValue(boom);
		await expect(remote(createApiKey).fn({ name: "ci" })).rejects.toBe(
			boom,
		);
	});
});

describe("listUsers", () => {
	const listed = {
		total: 1,
		users: [
			{
				id: "u1",
				name: "Ana",
				email: "ana@example.com",
				emailVerified: true,
				image: "https://example.com/ana.png",
				role: "analyst",
				createdAt: new Date("2026-01-01T00:00:00Z"),
				updatedAt: new Date("2026-01-02T00:00:00Z"),
				banned: false,
				banReason: "secret reason",
			},
		],
	};

	it("accepts an optional numeric offset", () => {
		const schema = remote(listUsers).schema;
		expect(schema?.safeParse({}).success).toBe(true);
		expect(schema?.safeParse({ offset: 20 }).success).toBe(true);
		expect(schema?.safeParse({ offset: "20" }).success).toBe(false);
	});

	it("rejects with 401 when signed out", async () => {
		await expectHttpError(remote(listUsers).fn({}), 401, "Unauthorized");
	});

	it.each(["user", "analyst", "modeller", "dataLoader"] as const)(
		"rejects with 403 for a %s, who lacks user:list",
		async (role) => {
			signedInAs(role);
			await expectHttpError(remote(listUsers).fn({}), 403, "Forbidden");
			expect(mocks.api.listUsers).not.toHaveBeenCalled();
		},
	);

	// Story 097-users-table-sorting, criterion 2: with neither sortBy nor sortDirection, sort by createdAt desc.
	it("lists from offset 0 by default with a page-size limit, newest first", async () => {
		const headers = signedInAs("admin");
		mocks.api.listUsers.mockResolvedValue(listed);

		await remote(listUsers).fn({});

		expect(mocks.api.listUsers).toHaveBeenCalledWith({
			headers,
			query: {
				offset: 0,
				limit: PAGE_SIZE,
				sortBy: "createdAt",
				sortDirection: "desc",
			},
		});
	});

	it("passes the requested offset with the default sort", async () => {
		const headers = signedInAs("admin");
		mocks.api.listUsers.mockResolvedValue(listed);

		await remote(listUsers).fn({ offset: 20 });

		expect(mocks.api.listUsers).toHaveBeenCalledWith({
			headers,
			query: {
				offset: 20,
				limit: PAGE_SIZE,
				sortBy: "createdAt",
				sortDirection: "desc",
			},
		});
	});

	describe("sorting (story 097-users-table-sorting)", () => {
		// Criterion 2: optional sortBy and sortDirection are accepted and passed to better-auth.
		it.each(["name", "email", "role", "createdAt"])(
			"accepts sortBy %s",
			(sortBy) => {
				const schema = remote(listUsers).schema;
				expect(schema?.safeParse({ sortBy }).success).toBe(true);
				expect(
					schema?.safeParse({
						offset: 20,
						sortBy,
						sortDirection: "asc",
					}).success,
				).toBe(true);
			},
		);

		it.each(["asc", "desc"])(
			"accepts sortDirection %s",
			(sortDirection) => {
				const schema = remote(listUsers).schema;
				expect(schema?.safeParse({ sortDirection }).success).toBe(true);
			},
		);

		it.each([
			["name", "asc"],
			["email", "desc"],
			["role", "asc"],
			["createdAt", "asc"],
		] as const)(
			"passes sortBy %s and sortDirection %s with the offset and page-size limit",
			async (sortBy, sortDirection) => {
				const headers = signedInAs("admin");
				mocks.api.listUsers.mockResolvedValue(listed);

				await remote(listUsers).fn({
					offset: 40,
					sortBy,
					sortDirection,
				});

				expect(mocks.api.listUsers).toHaveBeenCalledTimes(1);
				expect(mocks.api.listUsers).toHaveBeenCalledWith({
					headers,
					query: {
						offset: 40,
						limit: PAGE_SIZE,
						sortBy,
						sortDirection,
					},
				});
			},
		);

		it("defaults the direction to desc when only sortBy is given", async () => {
			const headers = signedInAs("admin");
			mocks.api.listUsers.mockResolvedValue(listed);

			await remote(listUsers).fn({ sortBy: "name" });

			expect(mocks.api.listUsers).toHaveBeenCalledWith({
				headers,
				query: {
					offset: 0,
					limit: PAGE_SIZE,
					sortBy: "name",
					sortDirection: "desc",
				},
			});
		});

		it("defaults the column to createdAt when only sortDirection is given", async () => {
			const headers = signedInAs("admin");
			mocks.api.listUsers.mockResolvedValue(listed);

			await remote(listUsers).fn({ sortDirection: "asc" });

			expect(mocks.api.listUsers).toHaveBeenCalledWith({
				headers,
				query: {
					offset: 0,
					limit: PAGE_SIZE,
					sortBy: "createdAt",
					sortDirection: "asc",
				},
			});
		});

		// Criterion 3: any other value is a validation error. SvelteKit validates the input against the schema
		// before the handler (and so better-auth) runs.
		it.each([
			"banned",
			"password",
			"id",
			"",
			"Name",
			"created_at",
			1,
			null,
		])("rejects sortBy %j", (sortBy) => {
			const schema = remote(listUsers).schema;
			expect(schema?.safeParse({ sortBy }).success).toBe(false);
			expect(
				schema?.safeParse({ offset: 0, sortBy, sortDirection: "asc" })
					.success,
			).toBe(false);
			expect(mocks.api.listUsers).not.toHaveBeenCalled();
		});

		it.each(["ASC", "Desc", "up", "ascending", "", 1, null])(
			"rejects sortDirection %j",
			(sortDirection) => {
				const schema = remote(listUsers).schema;
				expect(schema?.safeParse({ sortDirection }).success).toBe(
					false,
				);
				expect(
					schema?.safeParse({ sortBy: "name", sortDirection })
						.success,
				).toBe(false);
				expect(mocks.api.listUsers).not.toHaveBeenCalled();
			},
		);

		it("rejects with 401 when signed out, even with a valid sort", async () => {
			await expectHttpError(
				remote(listUsers).fn({ sortBy: "name", sortDirection: "asc" }),
				401,
				"Unauthorized",
			);
			expect(mocks.api.listUsers).not.toHaveBeenCalled();
		});

		it.each(["user", "analyst", "modeller", "dataLoader"] as const)(
			"rejects with 403 for a %s with a valid sort",
			async (role) => {
				signedInAs(role);
				await expectHttpError(
					remote(listUsers).fn({
						sortBy: "email",
						sortDirection: "desc",
					}),
					403,
					"Forbidden",
				);
				expect(mocks.api.listUsers).not.toHaveBeenCalled();
			},
		);
	});

	it("returns the total and only the public user fields", async () => {
		signedInAs("admin");
		mocks.api.listUsers.mockResolvedValue(listed);

		const u = listed.users[0];
		await expect(remote(listUsers).fn({})).resolves.toEqual({
			total: 1,
			users: [
				{
					id: u.id,
					name: u.name,
					email: u.email,
					emailVerified: u.emailVerified,
					image: u.image,
					role: u.role,
					createdAt: u.createdAt,
					updatedAt: u.updatedAt,
				},
			],
		});
	});

	// The client user schema needs image as string | null; better-auth may omit it or return null.
	it("returns image as null when better-auth omits it or returns null", async () => {
		signedInAs("admin");
		const base = listed.users[0];
		mocks.api.listUsers.mockResolvedValue({
			total: 2,
			users: [
				{ ...base, id: "u1", image: undefined },
				{ ...base, id: "u2", image: null },
			],
		});

		const result = (await remote(listUsers).fn({})) as {
			users: object[];
		};

		const expected = (id: string) => ({
			id,
			name: base.name,
			email: base.email,
			emailVerified: base.emailVerified,
			image: null,
			role: base.role,
			createdAt: base.createdAt,
			updatedAt: base.updatedAt,
		});
		expect(result).toStrictEqual({
			total: 2,
			users: [expected("u1"), expected("u2")],
		});
		for (const user of result.users) {
			expect("image" in user && user.image === null).toBe(true);
		}
	});
});

describe("createUser", () => {
	const input = {
		email: "new@example.com",
		password: "new-password-123",
		name: "New",
		role: "analyst" as const,
	};

	it("validates input with the create-user schema", () => {
		expect(remote(createUser).schema).toBe(createUserSchema);
	});

	it("rejects with 401 when signed out", async () => {
		await expectHttpError(
			remote(createUser).fn(input),
			401,
			"Unauthorized",
		);
	});

	it.each(["user", "analyst", "modeller", "dataLoader"] as const)(
		"rejects with 403 for a %s, who lacks user:create",
		async (role) => {
			signedInAs(role);
			await expectHttpError(
				remote(createUser).fn(input),
				403,
				"Forbidden",
			);
			expect(mocks.api.createUser).not.toHaveBeenCalled();
		},
	);

	it("creates the user with the request headers and returns success and the new id", async () => {
		const headers = signedInAs("admin");
		mocks.api.createUser.mockResolvedValue({
			user: { id: "new-id", email: input.email },
		});

		await expect(remote(createUser).fn(input)).resolves.toEqual({
			success: true,
			userId: "new-id",
		});

		expect(mocks.api.createUser).toHaveBeenCalledWith({
			headers,
			body: {
				email: input.email,
				password: input.password,
				name: input.name,
				role: input.role,
			},
		});
	});

	it.each([
		["with a secret-looking message", secretApiError],
		["without a code", apiError],
	])(
		"turns an APIError %s into a fixed invalid message (story 026, criterion 2)",
		async (_label, make) => {
			signedInAs("admin");
			mocks.api.createUser.mockRejectedValue(make());
			await expectGenericInvalid(
				remote(createUser).fn(input),
				"Could not create user",
			);
		},
	);

	// Story 026, criterion 3: a duplicate email and any other failure must be indistinguishable.
	it.each(["USER_ALREADY_EXISTS", "USER_ALREADY_EXISTS_USE_ANOTHER_EMAIL"])(
		"shows the same message for an existing email (%s) as for another failure (story 026, criterion 3)",
		async (code) => {
			signedInAs("admin");
			mocks.api.createUser.mockRejectedValueOnce(
				new APIError("BAD_REQUEST", {
					code,
					message: "User already exists. Use another email.",
				}),
			);
			const exists = await invalidIssues(remote(createUser).fn(input));

			mocks.api.createUser.mockRejectedValueOnce(
				secretApiError("BAD_REQUEST", "FAILED_TO_CREATE_USER"),
			);
			const other = await invalidIssues(remote(createUser).fn(input));

			expect(exists).toEqual(other);
			expect(exists).toEqual([{ message: "Could not create user" }]);
			const text = JSON.stringify([exists, other]).toLowerCase();
			expect(text).not.toContain("exist");
			expect(text).not.toContain("another email");
			expect(text).not.toContain("sk_live");
		},
	);

	it("rethrows an error that is not an APIError", async () => {
		signedInAs("admin");
		const boom = new Error("database down");
		mocks.api.createUser.mockRejectedValue(boom);
		await expect(remote(createUser).fn(input)).rejects.toBe(boom);
	});
});

describe("deleteUser", () => {
	it("requires a non-empty id", () => {
		const schema = remote(deleteUser).schema;
		expect(schema?.safeParse({ id: "u2" }).success).toBe(true);
		expect(schema?.safeParse({ id: "" }).success).toBe(false);
		expect(schema?.safeParse({}).success).toBe(false);
	});

	it("rejects with 401 when signed out", async () => {
		await expectHttpError(
			remote(deleteUser).fn({ id: "u2" }),
			401,
			"Unauthorized",
		);
	});

	it.each(["user", "analyst", "modeller", "dataLoader"] as const)(
		"rejects with 403 for a %s, who lacks user:delete",
		async (role) => {
			signedInAs(role);
			await expectHttpError(
				remote(deleteUser).fn({ id: "u2" }),
				403,
				"Forbidden",
			);
			expect(mocks.api.removeUser).not.toHaveBeenCalled();
		},
	);

	it("refuses with 403 to delete the signed-in admin's own account", async () => {
		signedInAs("admin", "me");
		await expectHttpError(
			remote(deleteUser).fn({ id: "me" }),
			403,
			"You cannot delete your own account",
		);
		expect(mocks.api.removeUser).not.toHaveBeenCalled();
	});

	it("removes another user with the request headers and returns success", async () => {
		const headers = signedInAs("admin", "me");
		mocks.api.removeUser.mockResolvedValue({ success: true, extra: "x" });

		await expect(remote(deleteUser).fn({ id: "u2" })).resolves.toEqual({
			success: true,
		});

		expect(mocks.api.removeUser).toHaveBeenCalledWith({
			headers,
			body: { userId: "u2" },
		});
	});

	it("passes through an unsuccessful removal", async () => {
		signedInAs("admin", "me");
		mocks.api.removeUser.mockResolvedValue({ success: false });
		await expect(remote(deleteUser).fn({ id: "u2" })).resolves.toEqual({
			success: false,
		});
	});

	it.each([
		["with a secret-looking message", secretApiError],
		["without a code", apiError],
	])(
		"turns an APIError %s into a fixed invalid message (story 026, criterion 2)",
		async (_label, make) => {
			signedInAs("admin", "me");
			mocks.api.removeUser.mockRejectedValue(make());
			await expectGenericInvalid(
				remote(deleteUser).fn({ id: "u2" }),
				"Could not delete user",
			);
		},
	);

	it("rethrows an error that is not an APIError", async () => {
		signedInAs("admin", "me");
		const boom = new Error("database down");
		mocks.api.removeUser.mockRejectedValue(boom);
		await expect(remote(deleteUser).fn({ id: "u2" })).rejects.toBe(boom);
	});
});
