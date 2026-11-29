import type { Permission, UserRole } from "#lib/features/auth/permissions.ts";
import { auth, db } from "#lib/server/auth.ts";
import {
	RolePermissions,
	roleHasPermissions,
} from "#lib/server/role-permissions.ts";
import { AUTH_DATABASE_URL, ORIGIN } from "$app/env/private";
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

// Story 021-api-key-permission-enforcement: runs the real better-auth configuration in `src/lib/server/auth.ts`
// against a throwaway SQLite database under os.tmpdir(), calling the api-key plugin's HTTP endpoints through
// `auth.handler` (criterion 6) as well as `auth.api.*` with session headers (what the profile page's remote
// functions call).
//
// Design under test: a better-auth `hooks.before` middleware in `auth.ts` maps
//   /api-key/create -> apiKey:create, /api-key/update -> apiKey:update, /api-key/delete -> apiKey:delete
// and, when a session exists, refuses with 403 (`APIError("FORBIDDEN")`) unless
// `roleHasPermissions({ role, permissions: [perm] })` from `#lib/server/role-permissions.ts` is true. With no
// session it defers to the plugin, which returns 401. `/api-key/get` and `/api-key/list` are unaffected.

vi.mock("$app/env/private", async () => {
	const { mkdtempSync } = await import("node:fs");
	const { tmpdir } = await import("node:os");
	const { join } = await import("node:path");
	const dir = mkdtempSync(join(tmpdir(), "lang3s-auth-api-key-perms-"));
	return {
		AUTH_DATABASE_URL: join(dir, "auth.db"),
		BETTER_AUTH_SECRET: "test-secret-0123456789abcdef0123456789abcdef",
		ORIGIN: "http://localhost:5173",
		ADMIN_PASSPHRASE: "correct-horse-battery-staple",
		ADDRESS_HEADER: undefined,
	};
});

// No SvelteKit request is in flight; `sveltekitCookies` skips cookie forwarding when the event is undefined.
vi.mock("$app/server", () => ({ getRequestEvent: () => undefined }));

// Wrap `roleHasPermissions` in a spy that delegates to the real implementation, so criterion 5 can check that
// the enforcement reads the same role permissions as `requirePermission` in `auth.remote.ts`.
vi.mock("#lib/server/role-permissions.ts", async (importOriginal) => {
	const actual =
		await importOriginal<
			typeof import("#lib/server/role-permissions.ts")
		>();
	return { ...actual, roleHasPermissions: vi.fn(actual.roleHasPermissions) };
});

type Account = { name: string; email: string; password: string };

const ACCOUNTS: Record<UserRole, Account> = {
	admin: {
		name: "Admin",
		email: "admin@example.com",
		password: "admin-password-123",
	},
	user: {
		name: "Ursula",
		email: "user@example.com",
		password: "user-password-123",
	},
	analyst: {
		name: "Ana",
		email: "analyst@example.com",
		password: "analyst-password-1",
	},
	modeller: {
		name: "Mo",
		email: "modeller@example.com",
		password: "modeller-password-1",
	},
	dataLoader: {
		name: "Dee",
		email: "dataloader@example.com",
		password: "dataloader-password-1",
	},
};

const DENIED = ["user", "analyst"] as const;
const ALLOWED = ["modeller", "dataLoader", "admin"] as const;

type KeyRow = {
	id: string;
	name: string | null;
	enabled: number | boolean;
	referenceId: string;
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

function countKeys(): number {
	const row = db.prepare("SELECT COUNT(*) AS n FROM apikey").get() as {
		n: number;
	};
	return row.n;
}

function keyRow(id: string): KeyRow | undefined {
	return db
		.prepare(
			"SELECT id, name, enabled, referenceId FROM apikey WHERE id = ?",
		)
		.get(id) as KeyRow | undefined;
}

function request(
	method: "GET" | "POST",
	route: string,
	body?: unknown,
	headers?: HeadersInit,
): Request {
	const h = new Headers(headers);
	h.set("origin", ORIGIN);
	if (body !== undefined) h.set("content-type", "application/json");
	return new Request(`${ORIGIN}/api/auth${route}`, {
		method,
		headers: h,
		body: body === undefined ? undefined : JSON.stringify(body),
	});
}

async function call(
	method: "GET" | "POST",
	route: string,
	body?: unknown,
	headers?: HeadersInit,
): Promise<Response> {
	return auth.handler(request(method, route, body, headers));
}

/** Creates a user server-side, with no request context, and returns its id. */
async function seedUser(role: UserRole): Promise<string> {
	const result = await auth.api.createUser({
		body: { ...ACCOUNTS[role], role },
	});
	return result.user.id;
}

/** Signs in through the HTTP endpoint and returns request headers that carry the session cookie. */
async function sessionHeaders(role: UserRole): Promise<Headers> {
	const { email, password } = ACCOUNTS[role];
	const res = await call("POST", "/sign-in/email", { email, password });
	expect(res.status).toBe(200);
	const cookie = res.headers
		.getSetCookie()
		.map((c) => c.split(";")[0])
		.join("; ");
	expect(cookie).toContain("session_token");
	return new Headers({ cookie, origin: ORIGIN });
}

/** Seeds a user with `role` and signs them in. */
async function signedIn(
	role: UserRole,
): Promise<{ id: string; headers: Headers }> {
	const id = await seedUser(role);
	return { id, headers: await sessionHeaders(role) };
}

/** Creates a key for `userId` server-side (no headers), the way a trusted server call can. */
async function seedKey(
	userId: string,
	name = "seeded",
): Promise<{ id: string; key: string }> {
	const created = await auth.api.createApiKey({ body: { name, userId } });
	expect(keyRow(created.id)).toBeDefined();
	return { id: created.id, key: created.key };
}

beforeAll(async () => {
	const { runMigrations } = await getMigrations(auth.options);
	await runMigrations();
});

const actualRolePermissions = await vi.importActual<
	typeof import("#lib/server/role-permissions.ts")
>("#lib/server/role-permissions.ts");

function restoreRoleHasPermissions(): void {
	vi.mocked(roleHasPermissions)
		.mockReset()
		.mockImplementation(actualRolePermissions.roleHasPermissions);
}

beforeEach(() => {
	resetTables();
	restoreRoleHasPermissions();
});

afterAll(() => {
	db.close();
	rmSync(path.dirname(AUTH_DATABASE_URL), { recursive: true, force: true });
});

describe("harness", () => {
	it("starts from an empty apikey table and can seed a key server-side", async () => {
		expect(countKeys()).toBe(0);
		const id = await seedUser("user");
		const { id: keyId } = await seedKey(id);
		expect(keyRow(keyId)?.referenceId).toBe(id);
		expect(countKeys()).toBe(1);
	});
});

describe("criterion 1: user and analyst cannot create keys", () => {
	it.each(DENIED)(
		"POST /api/auth/api-key/create as a %s returns 403 and stores no key",
		async (role) => {
			const { headers } = await signedIn(role);

			const res = await call(
				"POST",
				"/api-key/create",
				{ name: "mine" },
				headers,
			);

			expect(res.status).toBe(403);
			expect(countKeys()).toBe(0);
		},
	);

	it.each(DENIED)(
		"does not return a key in the body of a refused create as a %s",
		async (role) => {
			const { headers } = await signedIn(role);

			const res = await call(
				"POST",
				"/api-key/create",
				{ name: "mine" },
				headers,
			);

			expect(res.status).toBe(403);
			const text = await res.text();
			expect(text).not.toContain("lang3s-api-key-");
		},
	);

	it.each(DENIED)(
		"auth.api.createApiKey with a %s session throws a 403 and stores no key",
		async (role) => {
			const { headers } = await signedIn(role);

			await expect(
				auth.api.createApiKey({ headers, body: { name: "mine" } }),
			).rejects.toMatchObject({ statusCode: 403 });
			expect(countKeys()).toBe(0);
		},
	);

	it("refuses a create authenticated by the API key of a modeller whose role was changed to user", async () => {
		const { id } = await signedIn("modeller");
		const { key } = await seedKey(id, "ci");
		db.prepare("UPDATE user SET role = 'user' WHERE id = ?").run(id);
		db.prepare("DELETE FROM session WHERE userId = ?").run(id);

		const res = await call(
			"POST",
			"/api-key/create",
			{ name: "minted" },
			{ "lang3s-api-key": key },
		);

		expect(res.status).toBe(403);
		expect(countKeys()).toBe(1);
	});

	it("allows a create authenticated by the API key of a modeller who still has apiKey:create", async () => {
		const { id } = await signedIn("modeller");
		const { key } = await seedKey(id, "ci");
		db.prepare("DELETE FROM session WHERE userId = ?").run(id);

		const res = await call(
			"POST",
			"/api-key/create",
			{ name: "minted" },
			{ "lang3s-api-key": key },
		);

		expect(res.status).toBe(200);
		expect(countKeys()).toBe(2);
	});
});

describe("criterion 2: user and analyst cannot delete keys", () => {
	it.each(DENIED)(
		"POST /api/auth/api-key/delete of their own key as a %s returns 403 and the key still exists",
		async (role) => {
			const { id, headers } = await signedIn(role);
			const { id: keyId } = await seedKey(id);

			const res = await call(
				"POST",
				"/api-key/delete",
				{ keyId },
				headers,
			);

			expect(res.status).toBe(403);
			expect(keyRow(keyId)).toBeDefined();
			expect(countKeys()).toBe(1);
		},
	);

	it.each(DENIED)(
		"POST /api/auth/api-key/delete of another user's key as a %s returns 403 and the key still exists",
		async (role) => {
			const { headers } = await signedIn(role);
			const ownerId = await seedUser("modeller");
			const { id: keyId } = await seedKey(ownerId);

			const res = await call(
				"POST",
				"/api-key/delete",
				{ keyId },
				headers,
			);

			expect(res.status).toBe(403);
			expect(keyRow(keyId)?.referenceId).toBe(ownerId);
		},
	);

	it.each(DENIED)(
		"auth.api.deleteApiKey with a %s session throws a 403 and the key still exists",
		async (role) => {
			const { id, headers } = await signedIn(role);
			const { id: keyId } = await seedKey(id);

			await expect(
				auth.api.deleteApiKey({ headers, body: { keyId } }),
			).rejects.toMatchObject({ statusCode: 403 });
			expect(keyRow(keyId)).toBeDefined();
		},
	);
});

describe("criterion 3: user and analyst cannot update keys", () => {
	it.each(DENIED)(
		"POST /api/auth/api-key/update of their own key as a %s returns 403 and leaves name and enabled unchanged",
		async (role) => {
			const { id, headers } = await signedIn(role);
			const { id: keyId } = await seedKey(id, "original");
			const before = keyRow(keyId);

			const res = await call(
				"POST",
				"/api-key/update",
				{ keyId, name: "renamed", enabled: false },
				headers,
			);

			expect(res.status).toBe(403);
			const after = keyRow(keyId);
			expect(after?.name).toBe("original");
			expect(after?.enabled).toEqual(before?.enabled);
			expect(Boolean(after?.enabled)).toBe(true);
		},
	);

	it.each(DENIED)(
		"auth.api.updateApiKey with a %s session throws a 403 and leaves the key unchanged",
		async (role) => {
			const { id, headers } = await signedIn(role);
			const { id: keyId } = await seedKey(id, "original");

			await expect(
				auth.api.updateApiKey({
					headers,
					body: { keyId, name: "renamed" },
				}),
			).rejects.toMatchObject({ statusCode: 403 });
			expect(keyRow(keyId)?.name).toBe("original");
		},
	);

	it.each(ALLOWED)(
		"POST /api/auth/api-key/update of their own key as a %s succeeds",
		async (role) => {
			const { id, headers } = await signedIn(role);
			const { id: keyId } = await seedKey(id, "original");

			const res = await call(
				"POST",
				"/api-key/update",
				{ keyId, name: "renamed", enabled: false },
				headers,
			);

			expect(res.status).toBe(200);
			const after = keyRow(keyId);
			expect(after?.name).toBe("renamed");
			expect(Boolean(after?.enabled)).toBe(false);
		},
	);

	it("refuses update with 403 for a role that has create and delete but not apiKey:update", async () => {
		const { id, headers } = await signedIn("modeller");
		const { id: keyId } = await seedKey(id, "original");
		vi.mocked(roleHasPermissions).mockImplementation(
			({ permissions }) => !permissions.includes("apiKey:update"),
		);
		try {
			const res = await call(
				"POST",
				"/api-key/update",
				{ keyId, name: "renamed" },
				headers,
			);
			expect(res.status).toBe(403);
			expect(keyRow(keyId)?.name).toBe("original");

			const created = await call(
				"POST",
				"/api-key/create",
				{ name: "still-allowed" },
				headers,
			);
			expect(created.status).toBe(200);
		} finally {
			restoreRoleHasPermissions();
		}
	});
});

describe("criterion 4: modeller, dataLoader and admin manage their own keys", () => {
	it.each(ALLOWED)(
		"a %s can create, list and delete their own key over HTTP",
		async (role) => {
			const { id, headers } = await signedIn(role);

			const created = await call(
				"POST",
				"/api-key/create",
				{ name: "ci" },
				headers,
			);
			expect(created.status).toBe(200);
			const key = (await created.json()) as { id: string; key: string };
			expect(key.key.startsWith("lang3s-api-key-")).toBe(true);
			expect(keyRow(key.id)?.referenceId).toBe(id);

			const listed = await call(
				"GET",
				"/api-key/list",
				undefined,
				headers,
			);
			expect(listed.status).toBe(200);
			const list = (await listed.json()) as {
				apiKeys: { id: string; name: string }[];
			};
			expect(list.apiKeys.map((k) => k.id)).toEqual([key.id]);

			const deleted = await call(
				"POST",
				"/api-key/delete",
				{ keyId: key.id },
				headers,
			);
			expect(deleted.status).toBe(200);
			expect(keyRow(key.id)).toBeUndefined();
			expect(countKeys()).toBe(0);
		},
	);

	it.each(ALLOWED)(
		"a %s can create, list and delete their own key through auth.api with session headers",
		async (role) => {
			const { id, headers } = await signedIn(role);

			const created = await auth.api.createApiKey({
				headers,
				body: { name: "ci" },
			});
			expect(created.name).toBe("ci");
			expect(keyRow(created.id)?.referenceId).toBe(id);

			const listed = await auth.api.listApiKeys({ headers, query: {} });
			expect(listed.apiKeys.map((k) => k.id)).toEqual([created.id]);

			const deleted = await auth.api.deleteApiKey({
				headers,
				body: { keyId: created.id },
			});
			expect(deleted.success).toBe(true);
			expect(keyRow(created.id)).toBeUndefined();
		},
	);
});

describe("unauthenticated requests", () => {
	it("POST /api/auth/api-key/create with no session returns 401 and stores no key", async () => {
		const res = await call("POST", "/api-key/create", { name: "anon" });
		expect(res.status).toBe(401);
		expect(countKeys()).toBe(0);
	});

	it("POST /api/auth/api-key/update with no session returns 401 and leaves the key unchanged", async () => {
		const ownerId = await seedUser("modeller");
		const { id: keyId } = await seedKey(ownerId, "original");

		const res = await call("POST", "/api-key/update", {
			keyId,
			name: "renamed",
		});

		expect(res.status).toBe(401);
		expect(keyRow(keyId)?.name).toBe("original");
	});

	it("POST /api/auth/api-key/delete with no session returns 401 and the key still exists", async () => {
		const ownerId = await seedUser("modeller");
		const { id: keyId } = await seedKey(ownerId);

		const res = await call("POST", "/api-key/delete", { keyId });

		expect(res.status).toBe(401);
		expect(keyRow(keyId)).toBeDefined();
	});

	// Review T1: a body userId must not stand in for a session over HTTP.
	it("POST /api/auth/api-key/create with no session and a body userId returns 401 and stores no key", async () => {
		const modellerId = await seedUser("modeller");

		const res = await call("POST", "/api-key/create", {
			name: "spoof",
			userId: modellerId,
		});

		expect(res.status).toBe(401);
		expect(countKeys()).toBe(0);
		expect(await res.text()).not.toContain("lang3s-api-key-");
	});

	it("POST /api/auth/api-key/update with no session and a body userId returns 401 and leaves the key unchanged", async () => {
		const modellerId = await seedUser("modeller");
		const { id: keyId } = await seedKey(modellerId, "original");
		const before = keyRow(keyId);

		const res = await call("POST", "/api-key/update", {
			keyId,
			userId: modellerId,
			name: "renamed",
		});

		expect(res.status).toBe(401);
		expect(keyRow(keyId)).toEqual(before);
	});
});

describe("requests authenticated by the lang3s-api-key header on update and delete", () => {
	// Review T3.
	async function modellerWithKey(): Promise<{
		id: string;
		keyId: string;
		key: string;
	}> {
		const { id } = await signedIn("modeller");
		const { id: keyId, key } = await seedKey(id, "ci");
		db.prepare("DELETE FROM session WHERE userId = ?").run(id);
		return { id, keyId, key };
	}

	function demote(id: string): void {
		db.prepare("UPDATE user SET role = 'user' WHERE id = ?").run(id);
	}

	it("refuses an update with 403 for a key owner whose role was changed to user", async () => {
		const { id, keyId, key } = await modellerWithKey();
		demote(id);
		const before = keyRow(keyId);

		const res = await call(
			"POST",
			"/api-key/update",
			{ keyId, name: "renamed", enabled: false },
			{ "lang3s-api-key": key },
		);

		expect(res.status).toBe(403);
		expect(keyRow(keyId)).toEqual(before);
	});

	it("refuses a delete with 403 for a key owner whose role was changed to user", async () => {
		const { id, keyId, key } = await modellerWithKey();
		demote(id);

		const res = await call(
			"POST",
			"/api-key/delete",
			{ keyId },
			{ "lang3s-api-key": key },
		);

		expect(res.status).toBe(403);
		expect(keyRow(keyId)).toBeDefined();
		expect(countKeys()).toBe(1);
	});

	it("allows an update for an active modeller", async () => {
		const { keyId, key } = await modellerWithKey();

		const res = await call(
			"POST",
			"/api-key/update",
			{ keyId, name: "renamed" },
			{ "lang3s-api-key": key },
		);

		expect(res.status).toBe(200);
		expect(keyRow(keyId)?.name).toBe("renamed");
	});

	it("allows a delete for an active modeller", async () => {
		const { id, key } = await modellerWithKey();
		const { id: otherId } = await seedKey(id, "other");

		const res = await call(
			"POST",
			"/api-key/delete",
			{ keyId: otherId },
			{ "lang3s-api-key": key },
		);

		expect(res.status).toBe(200);
		expect(keyRow(otherId)).toBeUndefined();
		expect(countKeys()).toBe(1);
	});

	// The plugin refuses a key shorter than its default length with its own 403 "Invalid API key.", and an
	// unknown key of the right length with 401.
	const INVALID_KEYS: [string, (key: string) => string, number][] = [
		["a too-short", () => "lang3s-api-key-short", 403],
		[
			"an unknown full-length",
			(key) =>
				key.slice(0, -4) + (key.endsWith("zzzz") ? "yyyy" : "zzzz"),
			401,
		],
	];
	const MUTATING_ROUTES = [
		"/api-key/create",
		"/api-key/update",
		"/api-key/delete",
	] as const;

	it.each(
		MUTATING_ROUTES.flatMap((route) =>
			INVALID_KEYS.map(([label, makeKey, status]) => ({
				route,
				label,
				makeKey,
				status,
			})),
		),
	)(
		"rejects $route with $label key header with $status and changes nothing",
		async ({ route, makeKey, status }) => {
			const { keyId, key } = await modellerWithKey();
			const before = keyRow(keyId);

			const res = await call(
				"POST",
				route,
				route === "/api-key/create"
					? { name: "x" }
					: { keyId, name: "renamed" },
				{ "lang3s-api-key": makeKey(key) },
			);

			expect(res.status).toBe(status);
			const body = (await res.json()) as { message?: unknown };
			expect(body.message).toBe("Invalid API key.");
			expect(countKeys()).toBe(1);
			expect(keyRow(keyId)).toEqual(before);
		},
	);

	it.each(["/api-key/create", "/api-key/update", "/api-key/delete"])(
		"rejects %s with a disabled key's header and changes nothing",
		async (route) => {
			const { id, keyId, key } = await modellerWithKey();
			const { id: targetId } = await seedKey(id, "target");
			db.prepare("UPDATE apikey SET enabled = 0 WHERE id = ?").run(keyId);
			const before = keyRow(targetId);

			const res = await call(
				"POST",
				route,
				route === "/api-key/create"
					? { name: "x" }
					: { keyId: targetId, name: "renamed" },
				{ "lang3s-api-key": key },
			);

			expect(res.status).toBe(401);
			const body = (await res.json()) as { message?: unknown };
			expect(body.message).toBe("API Key is disabled");
			expect(countKeys()).toBe(2);
			expect(keyRow(targetId)).toEqual(before);
		},
	);
});

describe("stored roles that are null or empty", () => {
	// Review T4.
	it.each([
		["NULL", null],
		["''", ""],
	])(
		"POST /api/auth/api-key/create for a user whose stored role is %s returns 403 and stores no key",
		async (_label, role) => {
			const { id } = await signedIn("modeller");
			db.prepare("UPDATE user SET role = ? WHERE id = ?").run(role, id);
			const headers = await sessionHeaders("modeller");

			const res = await call(
				"POST",
				"/api-key/create",
				{ name: "mine" },
				headers,
			);

			expect(res.status).toBe(403);
			expect(countKeys()).toBe(0);
		},
	);
});

describe("routes outside the canonical api-key paths", () => {
	// Review T5: the router is strict about trailing slashes and case, and server-only endpoints have no HTTP path.
	it.each([
		["/api-key/create/", { name: "x" }],
		["/API-KEY/create", { name: "x" }],
	])(
		"POST /api/auth%s returns 404 and stores no key",
		async (route, body) => {
			const { headers } = await signedIn("modeller");

			const res = await call("POST", route, body, headers);

			expect(res.status).toBe(404);
			expect(countKeys()).toBe(0);
		},
	);

	it("POST /api/auth/api-key/delete-all-expired-api-keys returns 404 and deletes nothing", async () => {
		const { id, headers } = await signedIn("modeller");
		const { id: keyId } = await seedKey(id);
		db.prepare("UPDATE apikey SET expiresAt = ? WHERE id = ?").run(
			new Date(Date.now() - 60_000).toISOString(),
			keyId,
		);

		const res = await call(
			"POST",
			"/api-key/delete-all-expired-api-keys",
			{},
			headers,
		);

		expect(res.status).toBe(404);
		expect(keyRow(keyId)).toBeDefined();
	});

	it("POST /api/auth/api-key/verify returns 404 and changes nothing", async () => {
		const { id, headers } = await signedIn("modeller");
		const { id: keyId, key } = await seedKey(id);
		const before = keyRow(keyId);

		const res = await call("POST", "/api-key/verify", { key }, headers);

		expect(res.status).toBe(404);
		expect(countKeys()).toBe(1);
		expect(keyRow(keyId)).toEqual(before);
	});
});

describe("session lookup in the enforcement hook", () => {
	// Review D1: no headers means a trusted server call, so the hook skips the nested session lookup; when it does
	// look the session up it bypasses the cookie cache and does not refresh the session.
	afterEach(() => {
		vi.restoreAllMocks();
	});

	it("does not look up a session for a headerless server-side createApiKey", async () => {
		const userId = await seedUser("modeller");
		const spy = vi.spyOn(auth.api, "getSession");

		const created = await auth.api.createApiKey({
			body: { name: "seeded", userId },
		});

		expect(keyRow(created.id)?.referenceId).toBe(userId);
		expect(spy).not.toHaveBeenCalled();
	});

	it.each(["/api-key/create", "/api-key/update", "/api-key/delete"])(
		"looks up the session for HTTP %s with disableCookieCache and disableRefresh",
		async (route) => {
			const { id, headers } = await signedIn("modeller");
			const { id: keyId } = await seedKey(id);
			const spy = vi.spyOn(auth.api, "getSession");

			await call(
				"POST",
				route,
				route === "/api-key/create" ? { name: "x" } : { keyId },
				headers,
			);

			expect(spy).toHaveBeenCalledWith(
				expect.objectContaining({
					query: expect.objectContaining({
						disableCookieCache: true,
						disableRefresh: true,
					}),
				}),
			);
		},
	);
});

describe("read-only routes stay open", () => {
	it.each(DENIED)("a %s can list their own seeded keys", async (role) => {
		const { id, headers } = await signedIn(role);
		const { id: keyId } = await seedKey(id);

		const res = await call("GET", "/api-key/list", undefined, headers);

		expect(res.status).toBe(200);
		const body = (await res.json()) as { apiKeys: { id: string }[] };
		expect(body.apiKeys.map((k) => k.id)).toEqual([keyId]);
	});

	it.each(DENIED)("a %s can get their own seeded key", async (role) => {
		const { id, headers } = await signedIn(role);
		const { id: keyId } = await seedKey(id, "mine");

		const res = await call(
			"GET",
			`/api-key/get?id=${encodeURIComponent(keyId)}`,
			undefined,
			headers,
		);

		expect(res.status).toBe(200);
		const body = (await res.json()) as { id: string; name: string };
		expect(body.id).toBe(keyId);
		expect(body.name).toBe("mine");
	});
});

describe("criterion 5: enforcement reads RolePermissions through roleHasPermissions", () => {
	const ROUTES: [string, Permission][] = [
		["/api-key/create", "apiKey:create"],
		["/api-key/update", "apiKey:update"],
		["/api-key/delete", "apiKey:delete"],
	];

	afterEach(() => {
		restoreRoleHasPermissions();
	});

	it.each(ROUTES)(
		"checks %s against %s for the session user's role",
		async (route, permission) => {
			const { id, headers } = await signedIn("modeller");
			const { id: keyId } = await seedKey(id);
			vi.mocked(roleHasPermissions).mockClear();

			await call(
				"POST",
				route,
				route === "/api-key/create" ? { name: "x" } : { keyId },
				headers,
			);

			expect(roleHasPermissions).toHaveBeenCalledWith(
				expect.objectContaining({
					role: "modeller",
					permissions: [permission],
				}),
			);
		},
	);

	it("refuses a modeller once apiKey:create is removed from RolePermissions.modeller", async () => {
		const { headers } = await signedIn("modeller");
		const original = [...RolePermissions.modeller];
		RolePermissions.modeller = original.filter(
			(p) => p !== "apiKey:create",
		);
		try {
			const res = await call(
				"POST",
				"/api-key/create",
				{ name: "x" },
				headers,
			);
			expect(res.status).toBe(403);
			expect(countKeys()).toBe(0);
		} finally {
			RolePermissions.modeller = original;
		}
	});

	it("allows a user once apiKey:create is added to RolePermissions.user", async () => {
		const { headers } = await signedIn("user");
		const original = [...RolePermissions.user];
		RolePermissions.user = [...original, "apiKey:create"];
		try {
			const res = await call(
				"POST",
				"/api-key/create",
				{ name: "x" },
				headers,
			);
			expect(res.status).toBe(200);
			expect(countKeys()).toBe(1);
		} finally {
			RolePermissions.user = original;
		}
	});

	it("does not consult role permissions for list or get", async () => {
		const { id, headers } = await signedIn("user");
		const { id: keyId } = await seedKey(id);
		vi.mocked(roleHasPermissions).mockReturnValue(false);

		const listed = await call("GET", "/api-key/list", undefined, headers);
		const got = await call(
			"GET",
			`/api-key/get?id=${encodeURIComponent(keyId)}`,
			undefined,
			headers,
		);

		expect(listed.status).toBe(200);
		expect(got.status).toBe(200);
	});
});

describe("refusal response", () => {
	it.each(["/api-key/create", "/api-key/update", "/api-key/delete"])(
		"POST %s as a user responds 403 with the generic message Forbidden",
		async (route) => {
			const { id, headers } = await signedIn("user");
			const { id: keyId } = await seedKey(id);

			const res = await call(
				"POST",
				route,
				route === "/api-key/create" ? { name: "x" } : { keyId },
				headers,
			);

			expect(res.status).toBe(403);
			const body = (await res.json()) as { message?: unknown };
			expect(body.message).toBe("Forbidden");
		},
	);
});

describe("roles that are Object.prototype keys", () => {
	// Hardening (human-approved): a role stored in the database is untrusted. A role such as "constructor" must
	// be refused like any unknown role, not crash the permission lookup into a 500.
	it.each(["constructor", "__proto__", "toString", "hasOwnProperty"])(
		"POST /api/auth/api-key/create for a user whose stored role is %s returns 403 and stores no key",
		async (role) => {
			const { id } = await signedIn("user");
			db.prepare("UPDATE user SET role = ? WHERE id = ?").run(role, id);
			const headers = await sessionHeaders("user");

			const res = await call(
				"POST",
				"/api-key/create",
				{ name: "mine" },
				headers,
			);

			expect(res.status).toBe(403);
			expect(countKeys()).toBe(0);
		},
	);
});
