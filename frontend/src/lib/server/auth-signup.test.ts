import { auth, db, hasUsers } from "#lib/server/auth.ts";
import { AUTH_DATABASE_URL, ORIGIN } from "$app/env/private";
import { getMigrations } from "better-auth/db/migration";
import { rmSync } from "node:fs";
import path from "node:path";
import { tmpdir } from "node:os";
import {
	afterAll,
	beforeAll,
	beforeEach,
	describe,
	expect,
	it,
	vi,
} from "vitest";

// Story 020-closed-signup, criteria 1, 5 and 6: runs the real better-auth configuration in
// `src/lib/server/auth.ts` against a throwaway SQLite database under os.tmpdir().
//
// - Criterion 1: `POST /api/auth/sign-up/email` with a valid name, email and password returns a 4xx response
//   and creates no row in the `user` table. (The "after install" half lives in `install.test.ts`, because it
//   needs `installAdmin`.) Here "after" is also covered with an admin that already exists.
// - Criterion 5: an admin can still create users through `auth.api.createUser` with their session headers (what
//   the admin Users page's `createUser` form calls), and those users can log in. A non-admin session cannot.

vi.mock("$app/env/private", async () => {
	const { mkdtempSync } = await import("node:fs");
	const { tmpdir } = await import("node:os");
	const { join } = await import("node:path");
	const dir = mkdtempSync(join(tmpdir(), "lang3s-auth-signup-"));
	return {
		AUTH_DATABASE_URL: join(dir, "auth.db"),
		BETTER_AUTH_SECRET: "test-secret-0123456789abcdef0123456789abcdef",
		ORIGIN: "http://localhost:5173",
		ADMIN_PASSPHRASE: "correct-horse-battery-staple",
		ADDRESS_HEADER: undefined,
	};
});

// No SvelteKit request is in flight in these tests; `sveltekitCookies` skips cookie forwarding when the event
// is undefined.
vi.mock("$app/server", () => ({ getRequestEvent: () => undefined }));

const ADMIN = {
	name: "Admin",
	email: "admin@example.com",
	password: "admin-password-123",
};

function countUsers(): number {
	const row = db.prepare("SELECT COUNT(*) AS n FROM user").get() as {
		n: number;
	};
	return row.n;
}

function roleOf(email: string): string | undefined {
	const row = db
		.prepare("SELECT role FROM user WHERE email = ?")
		.get(email) as { role: string } | undefined;
	return row?.role;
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

function post(route: string, body: unknown, headers?: HeadersInit): Request {
	const h = new Headers(headers);
	h.set("content-type", "application/json");
	h.set("origin", ORIGIN);
	return new Request(`${ORIGIN}/api/auth${route}`, {
		method: "POST",
		headers: h,
		body: JSON.stringify(body),
	});
}

async function signUp(body: unknown): Promise<Response> {
	return auth.handler(post("/sign-up/email", body));
}

async function signIn(email: string, password: string): Promise<Response> {
	return auth.handler(post("/sign-in/email", { email, password }));
}

/** Signs in and returns request headers that carry the session cookie. */
async function sessionHeaders(
	email: string,
	password: string,
): Promise<Headers> {
	const res = await signIn(email, password);
	expect(res.status).toBe(200);
	const cookie = res.headers
		.getSetCookie()
		.map((c) => c.split(";")[0])
		.join("; ");
	expect(cookie).toContain("session_token");
	return new Headers({ cookie, origin: ORIGIN });
}

/** Creates a user server-side, with no request context, the way a trusted server call can. */
async function seedUser(
	u: { name: string; email: string; password: string },
	role: "admin" | "analyst" | "user",
): Promise<void> {
	await auth.api.createUser({ body: { ...u, role } });
}

beforeAll(async () => {
	const { runMigrations } = await getMigrations(auth.options);
	await runMigrations();
});

beforeEach(() => {
	resetTables();
});

afterAll(() => {
	db.close();
	rmSync(path.dirname(AUTH_DATABASE_URL), { recursive: true, force: true });
});

describe("harness", () => {
	it("loads the real auth instance against an empty, migrated temp database", () => {
		expect(AUTH_DATABASE_URL.startsWith(tmpdir())).toBe(true);
		expect(hasUsers()).toBe(false);
		expect(countUsers()).toBe(0);
	});
});

describe("criterion 1: public sign-up is disabled", () => {
	it("rejects POST /api/auth/sign-up/email on a fresh database with a 4xx and creates no user", async () => {
		const res = await signUp({
			name: "Mallory",
			email: "mallory@example.com",
			password: "mallory-password-1",
		});
		expect(res.status).toBeGreaterThanOrEqual(400);
		expect(res.status).toBeLessThan(500);
		expect(countUsers()).toBe(0);
		expect(hasUsers()).toBe(false);
	});

	it("rejects sign-up with a 4xx and creates no user once an admin exists", async () => {
		await seedUser(ADMIN, "admin");
		expect(countUsers()).toBe(1);

		const res = await signUp({
			name: "Mallory",
			email: "mallory@example.com",
			password: "mallory-password-1",
		});
		expect(res.status).toBeGreaterThanOrEqual(400);
		expect(res.status).toBeLessThan(500);
		expect(countUsers()).toBe(1);
		expect(roleOf("mallory@example.com")).toBeUndefined();
	});

	it("does not issue a session cookie for a rejected sign-up", async () => {
		const res = await signUp({
			name: "Mallory",
			email: "mallory@example.com",
			password: "mallory-password-1",
		});
		expect(res.status).toBeGreaterThanOrEqual(400);
		expect(
			res.headers
				.getSetCookie()
				.some((c) => c.includes("session_token=")),
		).toBe(false);
		const sessions = db
			.prepare("SELECT COUNT(*) AS n FROM session")
			.get() as { n: number };
		expect(sessions.n).toBe(0);
	});

	it("rejects sign-up even when the body tries to set role admin", async () => {
		const res = await signUp({
			name: "Mallory",
			email: "mallory@example.com",
			password: "mallory-password-1",
			role: "admin",
		});
		expect(res.status).toBeGreaterThanOrEqual(400);
		expect(res.status).toBeLessThan(500);
		expect(countUsers()).toBe(0);
	});

	it("rejects the server-side auth.api.signUpEmail call and creates no user", async () => {
		await expect(
			auth.api.signUpEmail({
				body: {
					name: "Mallory",
					email: "mallory@example.com",
					password: "mallory-password-1",
				},
			}),
		).rejects.toThrow();
		expect(countUsers()).toBe(0);
	});
});

describe("criterion 5: admins can still create users", () => {
	it("an admin session creates a user with the requested role, and that user can log in", async () => {
		await seedUser(ADMIN, "admin");
		const headers = await sessionHeaders(ADMIN.email, ADMIN.password);

		const result = await auth.api.createUser({
			headers,
			body: {
				name: "Ana",
				email: "ana@example.com",
				password: "analyst-password-1",
				role: "analyst",
			},
		});
		expect(result.user.email).toBe("ana@example.com");
		expect(countUsers()).toBe(2);
		expect(roleOf("ana@example.com")).toBe("analyst");

		const res = await signIn("ana@example.com", "analyst-password-1");
		expect(res.status).toBe(200);
		const body = (await res.json()) as { user: { email: string } };
		expect(body.user.email).toBe("ana@example.com");
	});

	it("an admin can create a user through POST /api/auth/admin/create-user", async () => {
		await seedUser(ADMIN, "admin");
		const headers = await sessionHeaders(ADMIN.email, ADMIN.password);

		const res = await auth.handler(
			post(
				"/admin/create-user",
				{
					name: "Ursula",
					email: "ursula@example.com",
					password: "user-password-123",
					role: "user",
				},
				headers,
			),
		);
		expect(res.status).toBe(200);
		expect(roleOf("ursula@example.com")).toBe("user");
		expect(
			(await signIn("ursula@example.com", "user-password-123")).status,
		).toBe(200);
	});

	it("a non-admin session cannot create users", async () => {
		await seedUser(ADMIN, "admin");
		await seedUser(
			{
				name: "Ana",
				email: "ana@example.com",
				password: "analyst-password-1",
			},
			"analyst",
		);
		const headers = await sessionHeaders(
			"ana@example.com",
			"analyst-password-1",
		);

		await expect(
			auth.api.createUser({
				headers,
				body: {
					name: "Eve",
					email: "eve@example.com",
					password: "eve-password-123",
					role: "admin",
				},
			}),
		).rejects.toThrow();
		expect(roleOf("eve@example.com")).toBeUndefined();
		expect(countUsers()).toBe(2);
	});

	it("an unauthenticated request to create-user is rejected", async () => {
		const res = await auth.handler(
			post("/admin/create-user", {
				name: "Eve",
				email: "eve@example.com",
				password: "eve-password-123",
				role: "admin",
			}),
		);
		expect(res.status).toBeGreaterThanOrEqual(400);
		expect(res.status).toBeLessThan(500);
		expect(countUsers()).toBe(0);
	});
});
