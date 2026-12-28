import { auth, db, hasUsers } from "#lib/server/auth.ts";
import { installAdmin } from "#lib/server/install.ts";
import { ADMIN_PASSPHRASE, AUTH_DATABASE_URL, ORIGIN } from "$app/env/private";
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

// Story 020-closed-signup, criteria 1 to 4 and 6, against the real better-auth configuration in
// `src/lib/server/auth.ts` and a throwaway SQLite database under os.tmpdir().
//
// Interface under test (`src/lib/server/install.ts`):
//
//   installAdmin(input: { email, password, name, passphrase }): Promise<InstallResult>
//   type InstallResult = { ok: true; headers?: Headers } | { ok: false; field?: "passphrase"; message: string }
//
// - A wrong, empty or wrong-length passphrase returns
//   `{ ok: false, field: "passphrase", message: "Invalid admin passphrase" }` and creates no user.
// - When users already exist it returns `{ ok: false, message: "Already installed" }`.
// - Otherwise it calls `auth.api.createUser({ body: { email, password, name, role: "admin" } })` exactly once,
//   never `auth.api.signUpEmail`, and then signs the admin in with `auth.api.signInEmail`. If any step after
//   the passphrase check throws or fails, it removes any user it created (so `hasUsers()` is false again) and
//   returns `{ ok: false, message }` with a generic message that does not leak internal error text.
// - Calls are serialized by an install lock, so two concurrent calls create one admin.

vi.mock("$app/env/private", async () => {
	const { mkdtempSync } = await import("node:fs");
	const { tmpdir } = await import("node:os");
	const { join } = await import("node:path");
	const dir = mkdtempSync(join(tmpdir(), "lang3s-install-"));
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

// By default no SvelteKit request is in flight, so `sveltekitCookies` skips cookie forwarding. A test can set
// `requestEvent.current` to a fake event to observe the cookies better-auth forwards during install.
const requestEvent = vi.hoisted(() => ({
	current: undefined as
		| undefined
		| {
				url: URL;
				request: Request;
				cookies: { set: (...args: unknown[]) => void };
				getClientAddress: () => string;
		  },
}));
vi.mock("$app/server", () => ({
	getRequestEvent: () => requestEvent.current,
}));

const ADMIN = {
	name: "Admin",
	email: "admin@example.com",
	password: "admin-password-123",
};

const PASSPHRASE_ERROR = {
	ok: false,
	field: "passphrase",
	message: "Invalid admin passphrase",
};

const INTERNAL_SECRET = "sqlite internal detail 7f3a: /var/secret/path";

function count(table: string): number {
	const row = db.prepare(`SELECT COUNT(*) AS n FROM "${table}"`).get() as {
		n: number;
	};
	return row.n;
}

function users(): { email: string; role: string }[] {
	return db.prepare("SELECT email, role FROM user").all() as {
		email: string;
		role: string;
	}[];
}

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

function expectNoAccounts(): void {
	expect(hasUsers()).toBe(false);
	expect(count("user")).toBe(0);
	expect(count("account")).toBe(0);
	expect(count("session")).toBe(0);
}

function post(route: string, body: unknown): Request {
	return new Request(`${ORIGIN}/api/auth${route}`, {
		method: "POST",
		headers: { "content-type": "application/json", origin: ORIGIN },
		body: JSON.stringify(body),
	});
}

function install(
	overrides: Partial<typeof ADMIN & { passphrase: string }> = {},
) {
	return installAdmin({
		...ADMIN,
		passphrase: ADMIN_PASSPHRASE!,
		...overrides,
	});
}

beforeAll(async () => {
	const { runMigrations } = await getMigrations(auth.options);
	await runMigrations();
});

beforeEach(() => {
	resetTables();
});

afterEach(() => {
	vi.restoreAllMocks();
	requestEvent.current = undefined;
});

async function internalAdapter() {
	return (await auth.$context).internalAdapter;
}

afterAll(() => {
	db.close();
	rmSync(path.dirname(AUTH_DATABASE_URL), { recursive: true, force: true });
});

describe("criterion 2: install creates exactly one admin in one step", () => {
	it("returns ok and creates exactly one user, with role admin", async () => {
		const result = await install();
		expect(result.ok).toBe(true);
		expect(users()).toEqual([{ email: ADMIN.email, role: "admin" }]);
		expect(hasUsers()).toBe(true);
	});

	it("calls auth.api.createUser once with role admin and never calls signUpEmail", async () => {
		const createUser = vi.spyOn(auth.api, "createUser");
		const signUpEmail = vi.spyOn(auth.api, "signUpEmail");

		const result = await install();

		expect(result.ok).toBe(true);
		expect(signUpEmail).not.toHaveBeenCalled();
		expect(createUser).toHaveBeenCalledTimes(1);
		expect(createUser.mock.calls[0]?.[0]?.body).toMatchObject({
			email: ADMIN.email,
			password: ADMIN.password,
			name: ADMIN.name,
			role: "admin",
		});
	});

	it("does not promote the user with a raw UPDATE of the role column", async () => {
		const prepare = vi.spyOn(db, "prepare");

		const result = await install();

		expect(result.ok).toBe(true);
		const roleUpdates = prepare.mock.calls
			.map(([sql]) => String(sql))
			.filter((sql) =>
				/update\s+"?user"?\s+set\s+[^;]*"?role"?\s*=/i.test(sql),
			);
		expect(roleUpdates).toEqual([]);
	});

	it("signs the admin in as part of install", async () => {
		const signInEmail = vi.spyOn(auth.api, "signInEmail");

		const result = await install();

		expect(result.ok).toBe(true);
		expect(signInEmail).toHaveBeenCalledTimes(1);
		expect(signInEmail.mock.calls[0]?.[0]?.body).toMatchObject({
			email: ADMIN.email,
			password: ADMIN.password,
		});
		expect(count("session")).toBe(1);
	});

	it("forwards the session-token cookie to the current SvelteKit request during install", async () => {
		const set = vi.fn();
		// A real request event always provides the client IP, which the sign-in rate limit requires (story 025).
		requestEvent.current = {
			url: new URL(ORIGIN),
			request: new Request(ORIGIN),
			cookies: { set },
			getClientAddress: () => "127.0.0.1",
		};

		const result = await install();

		expect(result.ok).toBe(true);
		const names = set.mock.calls.map(([name]) => String(name));
		expect(names.some((name) => name.includes("session_token"))).toBe(true);
		const call = set.mock.calls.find(([name]) =>
			String(name).includes("session_token"),
		);
		expect(call?.[1]).toBeTruthy();
		expect(call?.[2]).toMatchObject({ path: "/" });
	});

	it("the installed admin can log in through POST /api/auth/sign-in/email", async () => {
		expect((await install()).ok).toBe(true);

		const res = await auth.handler(
			post("/sign-in/email", {
				email: ADMIN.email,
				password: ADMIN.password,
			}),
		);

		expect(res.status).toBe(200);
		const body = (await res.json()) as {
			token: string;
			user: { email: string; role: string };
		};
		expect(body.user.email).toBe(ADMIN.email);
		expect(body.user.role).toBe("admin");
		expect(body.token).toBeTruthy();
		expect(
			res.headers
				.getSetCookie()
				.some((c) => c.includes("session_token=")),
		).toBe(true);
	});

	it("the installed admin cannot log in with a wrong password", async () => {
		expect((await install()).ok).toBe(true);

		const res = await auth.handler(
			post("/sign-in/email", {
				email: ADMIN.email,
				password: "not-the-password",
			}),
		);

		expect(res.status).toBeGreaterThanOrEqual(400);
		expect(res.status).toBeLessThan(500);
	});
});

describe("criterion 1: sign-up stays closed after install", () => {
	it("rejects POST /api/auth/sign-up/email with a 4xx and the user count stays 1", async () => {
		expect((await install()).ok).toBe(true);
		expect(count("user")).toBe(1);

		const res = await auth.handler(
			post("/sign-up/email", {
				name: "Mallory",
				email: "mallory@example.com",
				password: "mallory-password-1",
			}),
		);

		expect(res.status).toBeGreaterThanOrEqual(400);
		expect(res.status).toBeLessThan(500);
		expect(count("user")).toBe(1);
		expect(users()).toEqual([{ email: ADMIN.email, role: "admin" }]);
	});
});

describe("criterion 3: a failure after the passphrase check leaves no user", () => {
	it("cleans up when signing in after createUser throws, and install can be retried", async () => {
		vi.spyOn(auth.api, "signInEmail").mockRejectedValueOnce(
			new Error(INTERNAL_SECRET),
		);

		const result = await install();

		expect(result.ok).toBe(false);
		expectNoAccounts();

		vi.restoreAllMocks();
		const retry = await install();
		expect(retry.ok).toBe(true);
		expect(users()).toEqual([{ email: ADMIN.email, role: "admin" }]);
	});

	it("returns ok false with no user when createUser itself throws, and install can be retried", async () => {
		vi.spyOn(auth.api, "createUser").mockRejectedValueOnce(
			new Error(INTERNAL_SECRET),
		);

		const result = await install();

		expect(result.ok).toBe(false);
		expectNoAccounts();

		vi.restoreAllMocks();
		const retry = await install();
		expect(retry.ok).toBe(true);
		expect(users()).toEqual([{ email: ADMIN.email, role: "admin" }]);
	});

	it("looks the user up by email and deletes nothing when createUser throws before writing a row", async () => {
		const cause = new Error(INTERNAL_SECRET);
		vi.spyOn(auth.api, "createUser").mockRejectedValueOnce(cause);
		const adapter = await internalAdapter();
		const findUserByEmail = vi.spyOn(adapter, "findUserByEmail");
		const deleteUser = vi.spyOn(adapter, "deleteUser");
		const consoleError = vi
			.spyOn(console, "error")
			.mockImplementation(() => {});

		const result = await install();

		expect(result).toEqual({
			ok: false,
			message: "Install failed. Check the details and try again.",
		});
		expect(findUserByEmail).toHaveBeenCalledTimes(1);
		expect(findUserByEmail).toHaveBeenCalledWith(ADMIN.email);
		expect(deleteUser).not.toHaveBeenCalled();
		expect(consoleError).toHaveBeenCalledTimes(1);
		expect(consoleError).toHaveBeenCalledWith("Install failed", cause);
		expect(
			consoleError.mock.calls.some(
				([label]) => label === "Install cleanup failed",
			),
		).toBe(false);
		expectNoAccounts();
	});

	it("removes the user when createUser writes the row and then throws", async () => {
		const original = auth.api.createUser;
		vi.spyOn(auth.api, "createUser").mockImplementationOnce(
			async (args) => {
				await original(args);
				throw new Error(INTERNAL_SECRET);
			},
		);

		const result = await install();

		expect(result.ok).toBe(false);
		expectNoAccounts();

		vi.restoreAllMocks();
		expect((await install()).ok).toBe(true);
		expect(count("user")).toBe(1);
	});

	const invalidInputs: [string, Partial<typeof ADMIN>][] = [
		["an invalid email", { email: "not-an-email" }],
		["an empty password", { password: "" }],
		["a 7-character password", { password: "x".repeat(7) }],
	];

	it.each(invalidInputs)(
		"rejects %s in install validation (installSchema) before calling better-auth",
		async (_label, overrides) => {
			const createUser = vi.spyOn(auth.api, "createUser");
			const signInEmail = vi.spyOn(auth.api, "signInEmail");

			const result = await install(overrides);

			expect(result.ok).toBe(false);
			expect(createUser).not.toHaveBeenCalled();
			expect(signInEmail).not.toHaveBeenCalled();
			expectNoAccounts();
		},
	);

	it("cleans up a mixed-case email install when sign-in fails, and a retry with the same email succeeds", async () => {
		vi.spyOn(auth.api, "signInEmail").mockRejectedValueOnce(
			new Error(INTERNAL_SECRET),
		);

		const result = await install({ email: "Admin@Example.com" });

		expect(result.ok).toBe(false);
		expectNoAccounts();

		vi.restoreAllMocks();
		const retry = await install({ email: "Admin@Example.com" });
		expect(retry.ok).toBe(true);
		expect(users()).toEqual([
			{ email: "admin@example.com", role: "admin" },
		]);
	});

	it("deletes exactly the created user by id when createUser succeeds and sign-in fails", async () => {
		const createUser = vi.spyOn(auth.api, "createUser");
		const signInEmail = vi
			.spyOn(auth.api, "signInEmail")
			.mockRejectedValueOnce(new Error(INTERNAL_SECRET));
		const adapter = await internalAdapter();
		const deleteUser = vi.spyOn(adapter, "deleteUser");
		const findUserByEmail = vi.spyOn(adapter, "findUserByEmail");

		const result = await install();

		expect(result.ok).toBe(false);
		expect(createUser).toHaveBeenCalledTimes(1);
		expect(signInEmail).toHaveBeenCalledTimes(1);
		// createUser looks the email up internally, so count only lookups made after sign-in failed (cleanup).
		const signInAt = signInEmail.mock.invocationCallOrder[0] ?? 0;
		const lookupsDuringCleanup =
			findUserByEmail.mock.invocationCallOrder.filter(
				(order) => order > signInAt,
			);
		expect(lookupsDuringCleanup).toEqual([]);
		const created = (await createUser.mock.results[0]?.value) as {
			user: { id: string };
		};
		expect(created.user.id).toBeTruthy();
		expect(deleteUser).toHaveBeenCalledTimes(1);
		expect(deleteUser).toHaveBeenCalledWith(created.user.id);
		expectNoAccounts();
	});

	it("still returns the generic failure when cleanup itself throws, logs it, and releases the lock", async () => {
		const CLEANUP_SECRET =
			"cleanup internal detail 9c1e: /var/cleanup/path";
		const cleanupError = new Error(CLEANUP_SECRET);
		vi.spyOn(auth.api, "signInEmail").mockRejectedValueOnce(
			new Error(INTERNAL_SECRET),
		);
		vi.spyOn(await internalAdapter(), "deleteUser").mockRejectedValue(
			cleanupError,
		);
		const consoleError = vi
			.spyOn(console, "error")
			.mockImplementation(() => {});

		const outcome = await install().then(
			(value) => ({ resolved: true as const, value }),
			(error: unknown) => ({ resolved: false as const, error }),
		);

		expect(outcome).toEqual({
			resolved: true,
			value: {
				ok: false,
				message: "Install failed. Check the details and try again.",
			},
		});
		if (!outcome.resolved || outcome.value.ok) return;
		expect(outcome.value.message).not.toContain("9c1e");
		expect(outcome.value.message).not.toContain("/var/cleanup/path");
		expect(outcome.value.message).not.toContain("7f3a");
		expect(
			consoleError.mock.calls.some((args) => args.includes(cleanupError)),
		).toBe(true);
		expect(consoleError).toHaveBeenCalledWith(
			"Install cleanup failed",
			cleanupError,
		);

		// The lock is released: the next call completes rather than waiting forever. Cleanup failed, so the
		// orphan row may remain and the honest outcome is either a fresh install or "Already installed".
		vi.restoreAllMocks();
		const next = await install();
		expect(
			next.ok === true ||
				(next.ok === false && next.message === "Already installed"),
		).toBe(true);
	});

	it("does not leak internal error text in the failure message", async () => {
		vi.spyOn(auth.api, "signInEmail").mockRejectedValueOnce(
			new Error(INTERNAL_SECRET),
		);

		const result = await install();

		expect(result.ok).toBe(false);
		if (result.ok) return;
		expect(typeof result.message).toBe("string");
		expect(result.message.length).toBeGreaterThan(0);
		expect(result.message).not.toContain("7f3a");
		expect(result.message).not.toContain("/var/secret/path");
		expect(result.message).not.toContain("sqlite");
		expect(result.field).toBeUndefined();
	});

	it("logs the underlying error server-side under an Install failed label", async () => {
		const cause = new Error(INTERNAL_SECRET);
		vi.spyOn(auth.api, "signInEmail").mockRejectedValueOnce(cause);
		const consoleError = vi
			.spyOn(console, "error")
			.mockImplementation(() => {});

		const result = await install();

		expect(result.ok).toBe(false);
		expect(consoleError).toHaveBeenCalledTimes(1);
		expect(consoleError).toHaveBeenCalledWith("Install failed", cause);
	});

	it("does not leak internal error text when createUser throws", async () => {
		vi.spyOn(auth.api, "createUser").mockRejectedValueOnce(
			new Error(INTERNAL_SECRET),
		);

		const result = await install();

		expect(result.ok).toBe(false);
		if (result.ok) return;
		expect(result.message).not.toContain("7f3a");
		expect(result.message).not.toContain("/var/secret/path");
	});
});

describe("criterion 4: a wrong passphrase creates no user", () => {
	const wrong: [string, string][] = [
		["a wrong passphrase of a different length", "wrong"],
		["an empty passphrase", ""],
		[
			"a wrong passphrase of the same length",
			"x".repeat("correct-horse-battery-staple".length),
		],
		[
			"the passphrase with a trailing space",
			"correct-horse-battery-staple ",
		],
		["the passphrase in a different case", "CORRECT-HORSE-BATTERY-STAPLE"],
	];

	it.each(wrong)(
		"returns the passphrase field error for %s",
		async (_label, passphrase) => {
			const createUser = vi.spyOn(auth.api, "createUser");
			const signUpEmail = vi.spyOn(auth.api, "signUpEmail");

			const result = await install({ passphrase });

			expect(result).toEqual(PASSPHRASE_ERROR);
			expect(createUser).not.toHaveBeenCalled();
			expect(signUpEmail).not.toHaveBeenCalled();
			expectNoAccounts();
		},
	);

	it("still returns the passphrase field error once installed, without touching users", async () => {
		expect((await install()).ok).toBe(true);
		const createUser = vi.spyOn(auth.api, "createUser");

		const result = await install({
			email: "eve@example.com",
			passphrase: "wrong",
		});

		expect(result).toEqual(PASSPHRASE_ERROR);
		expect(createUser).not.toHaveBeenCalled();
		expect(count("user")).toBe(1);
	});
});

describe("already installed", () => {
	it("returns Already installed and creates no second user", async () => {
		expect((await install()).ok).toBe(true);
		const createUser = vi.spyOn(auth.api, "createUser");

		const result = await install({
			email: "second@example.com",
			name: "Second",
		});

		expect(result).toEqual({ ok: false, message: "Already installed" });
		expect(createUser).not.toHaveBeenCalled();
		expect(users()).toEqual([{ email: ADMIN.email, role: "admin" }]);
	});

	it("does not delete the existing admin when install is refused", async () => {
		expect((await install()).ok).toBe(true);

		await install({ email: "second@example.com" });
		await install({ passphrase: "wrong" });

		expect(users()).toEqual([{ email: ADMIN.email, role: "admin" }]);
		const res = await auth.handler(
			post("/sign-in/email", {
				email: ADMIN.email,
				password: ADMIN.password,
			}),
		);
		expect(res.status).toBe(200);
	});

	it("refuses a second install before sign-in, and the existing admin remains and can sign in", async () => {
		expect((await install()).ok).toBe(true);
		const signInEmail = vi.spyOn(auth.api, "signInEmail");

		const result = await install({ email: "second@example.com" });

		expect(result).toEqual({ ok: false, message: "Already installed" });
		expect(signInEmail).not.toHaveBeenCalled();
		expect(users()).toEqual([{ email: ADMIN.email, role: "admin" }]);

		vi.restoreAllMocks();
		const res = await auth.handler(
			post("/sign-in/email", {
				email: ADMIN.email,
				password: ADMIN.password,
			}),
		);
		expect(res.status).toBe(200);
	});
});

describe("concurrency", () => {
	it("two concurrent installs create exactly one admin", async () => {
		const results = await Promise.all([
			install({ email: "first@example.com" }),
			install({ email: "second@example.com" }),
		]);

		expect(results.filter((r) => r.ok)).toHaveLength(1);
		expect(results.filter((r) => !r.ok)).toEqual([
			{ ok: false, message: "Already installed" },
		]);
		expect(count("user")).toBe(1);
		expect(users()[0].role).toBe("admin");
	});

	it("serializes installs even when createUser is slow", async () => {
		const original = auth.api.createUser;
		const createUser = vi
			.spyOn(auth.api, "createUser")
			.mockImplementation(async (args) => {
				await new Promise((resolve) => setTimeout(resolve, 25));
				return original(args);
			});

		const results = await Promise.all([
			install({ email: "first@example.com" }),
			install({ email: "second@example.com" }),
			install({ email: "third@example.com" }),
		]);

		expect(results.filter((r) => r.ok)).toHaveLength(1);
		expect(createUser).toHaveBeenCalledTimes(1);
		expect(count("user")).toBe(1);
	});

	it("a failed install releases the lock so a concurrent retry can succeed", async () => {
		vi.spyOn(auth.api, "signInEmail").mockRejectedValueOnce(
			new Error(INTERNAL_SECRET),
		);

		const [first, second] = await Promise.all([install(), install()]);

		expect(first.ok).toBe(false);
		expect(second.ok).toBe(true);
		expect(users()).toEqual([{ email: ADMIN.email, role: "admin" }]);
	});
});
