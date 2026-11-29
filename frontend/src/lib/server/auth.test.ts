import {
	admin,
	analyst,
	dataLoader,
	modeller,
	user,
} from "#lib/features/auth/permissions.ts";
import { auth, db, getPermissionsForRole } from "#lib/server/auth.ts";
import { loginEmailLimiter, loginIpLimiter } from "#lib/server/rate-limit.ts";
import { AUTH_DATABASE_URL, ORIGIN } from "$app/env/private";
import { getMigrations } from "better-auth/db/migration";
import { rmSync } from "node:fs";
import path from "node:path";
import {
	afterAll,
	beforeAll,
	beforeEach,
	describe,
	expect,
	it,
	vi,
} from "vitest";

// Configuration of the real better-auth instance in `src/lib/server/auth.ts`, exercised against a throwaway
// SQLite database under os.tmpdir(). Where a setting has no observable behavior here (for example `autoSignIn`
// with sign-up disabled, or the disabled rate limit), the test reads it from `auth.options`.

vi.mock("$app/env/private", async () => {
	const { mkdtempSync } = await import("node:fs");
	const { tmpdir } = await import("node:os");
	const { join } = await import("node:path");
	const dir = mkdtempSync(join(tmpdir(), "lang3s-auth-config-"));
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

const ADMIN = {
	name: "Admin",
	email: "admin@example.com",
	password: "admin-password-123",
};

type Role = "admin" | "user" | "analyst" | "modeller" | "dataLoader";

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

function roleOf(email: string): string | undefined {
	const row = db
		.prepare("SELECT role FROM user WHERE email = ?")
		.get(email) as { role: string } | undefined;
	return row?.role;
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

async function signIn(email: string, password: string): Promise<Response> {
	return auth.handler(request("POST", "/sign-in/email", { email, password }));
}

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
	return new Headers({ cookie, origin: ORIGIN });
}

async function seedUser(
	u: { name: string; email: string; password: string },
	role?: Role,
): Promise<string> {
	const result = await auth.api.createUser({
		body: role === undefined ? { ...u } : { ...u, role },
	});
	return result.user.id;
}

async function adminHeaders(): Promise<Headers> {
	await seedUser(ADMIN, "admin");
	return sessionHeaders(ADMIN.email, ADMIN.password);
}

function decodeJwt(token: string): {
	header: Record<string, unknown>;
	payload: Record<string, unknown>;
} {
	const [header, payload] = token.split(".");
	return {
		header: JSON.parse(Buffer.from(header, "base64url").toString("utf8")),
		payload: JSON.parse(Buffer.from(payload, "base64url").toString("utf8")),
	};
}

function pluginOptions(id: string): Record<string, unknown> {
	const plugin = (auth.options.plugins ?? []).find((p) => p.id === id) as
		{ options?: Record<string, unknown> } | undefined;
	expect(plugin).toBeDefined();
	return plugin?.options ?? {};
}

beforeAll(async () => {
	const { runMigrations } = await getMigrations(auth.options);
	await runMigrations();
});

beforeEach(() => {
	resetTables();
	// Story 025: failed sign-ins in one test must not rate-limit sign-ins in the next.
	loginEmailLimiter.reset();
	loginIpLimiter.reset();
});

afterAll(() => {
	db.close();
	rmSync(path.dirname(AUTH_DATABASE_URL), { recursive: true, force: true });
});

describe("getPermissionsForRole", () => {
	it.each([
		["admin", admin.statements],
		["modeller", modeller.statements],
		["analyst", analyst.statements],
		["dataLoader", dataLoader.statements],
		["user", user.statements],
	] as const)("returns the %s role's statements", (role, statements) => {
		expect(getPermissionsForRole(role)).toBe(statements);
	});

	it.each([
		["null", null],
		["undefined", undefined],
		["an unknown role", "superuser"],
		["an empty string", ""],
	] as const)(
		"falls back to the user role's statements for %s",
		(_label, role) => {
			expect(getPermissionsForRole(role)).toBe(user.statements);
		},
	);

	// Story 021-api-key-permission-enforcement: apiKey:update is granted with create and delete.
	it.each(["admin", "modeller", "dataLoader"] as const)(
		"grants %s apiKey create, update and delete",
		(role) => {
			expect(getPermissionsForRole(role).apiKey).toEqual([
				"create",
				"update",
				"delete",
			]);
		},
	);

	it.each(["user", "analyst"] as const)(
		"grants %s no apiKey permissions",
		(role) => {
			expect(getPermissionsForRole(role).apiKey).toBeUndefined();
		},
	);

	it("gives each role a distinct set of statements", () => {
		const all = [
			admin.statements,
			modeller.statements,
			analyst.statements,
			dataLoader.statements,
			user.statements,
		];
		expect(new Set(all).size).toBe(all.length);
		expect(getPermissionsForRole("admin")).not.toEqual(user.statements);
	});
});

describe("JWT issued by /api/auth/token", () => {
	it.each(["admin", "analyst", "modeller", "dataLoader", "user"] as const)(
		"carries the %s user's id, role and permissions",
		async (role) => {
			const email = `${role.toLowerCase()}@example.com`;
			const password = `${role}-password-1`;
			const id = await seedUser({ name: role, email, password }, role);
			const headers = await sessionHeaders(email, password);

			const res = await auth.handler(
				request("GET", "/token", undefined, headers),
			);

			expect(res.status).toBe(200);
			const { token } = (await res.json()) as { token: string };
			const { header, payload } = decodeJwt(token);
			expect(header.alg).toBe("RS256");
			expect(payload.id).toBe(id);
			expect(payload.role).toBe(role);
			expect(payload.permissions).toEqual(getPermissionsForRole(role));
		},
	);

	// Story 021-api-key-permission-enforcement: the apiKey:update permission reaches the backend in the JWT.
	it.each(["admin", "modeller", "dataLoader"] as const)(
		"carries apiKey create, update and delete for a %s",
		async (role) => {
			const email = `${role.toLowerCase()}@example.com`;
			const password = `${role}-password-1`;
			await seedUser({ name: role, email, password }, role);
			const headers = await sessionHeaders(email, password);

			const res = await auth.handler(
				request("GET", "/token", undefined, headers),
			);

			expect(res.status).toBe(200);
			const { token } = (await res.json()) as { token: string };
			const permissions = decodeJwt(token).payload.permissions as Record<
				string,
				string[]
			>;
			expect(permissions.apiKey).toEqual(["create", "update", "delete"]);
		},
	);

	it.each(["user", "analyst"] as const)(
		"carries no apiKey permissions for a %s",
		async (role) => {
			const email = `${role.toLowerCase()}@example.com`;
			const password = `${role}-password-1`;
			await seedUser({ name: role, email, password }, role);
			const headers = await sessionHeaders(email, password);

			const res = await auth.handler(
				request("GET", "/token", undefined, headers),
			);

			expect(res.status).toBe(200);
			const { token } = (await res.json()) as { token: string };
			const permissions = decodeJwt(token).payload.permissions as Record<
				string,
				string[]
			>;
			expect(permissions.apiKey).toBeUndefined();
		},
	);

	it("publishes an RS256 signing key in the JWKS", async () => {
		await adminHeaders();
		const headers = await sessionHeaders(ADMIN.email, ADMIN.password);
		expect(
			(await auth.handler(request("GET", "/token", undefined, headers)))
				.status,
		).toBe(200);

		const res = await auth.handler(request("GET", "/jwks"));

		expect(res.status).toBe(200);
		const { keys } = (await res.json()) as {
			keys: { alg?: string; kty: string }[];
		};
		expect(keys.length).toBeGreaterThan(0);
		expect(keys[0].kty).toBe("RSA");
		expect(keys[0].alg).toBe("RS256");
	});

	it("rotates keys every 30 days with a 2-day grace period", () => {
		const jwks = pluginOptions("jwt").jwks as {
			rotationInterval: number;
			gracePeriod: number;
			keyPairConfig: { alg: string };
		};
		expect(jwks.rotationInterval).toBe(2_592_000);
		expect(jwks.gracePeriod).toBe(172_800);
		expect(jwks.keyPairConfig).toEqual({ alg: "RS256" });
	});
});

describe("email and password limits", () => {
	async function setPassword(newPassword: string): Promise<Response> {
		const headers = await adminHeaders();
		const userId = await seedUser({
			name: "Ana",
			email: "ana@example.com",
			password: "analyst-password-1",
		});
		return auth.handler(
			request(
				"POST",
				"/admin/set-user-password",
				{ userId, newPassword },
				headers,
			),
		);
	}

	it.each([
		["8 characters", "a".repeat(8)],
		["128 characters", "a".repeat(128)],
	])("accepts a password of %s", async (_label, password) => {
		const res = await setPassword(password);
		expect(res.status).toBe(200);
		expect((await signIn("ana@example.com", password)).status).toBe(200);
	});

	it.each([
		["7 characters", "a".repeat(7)],
		["129 characters", "a".repeat(129)],
	])("rejects a password of %s", async (_label, password) => {
		const res = await setPassword(password);
		expect(res.status).toBe(400);
		expect((await signIn("ana@example.com", password)).status).not.toBe(
			200,
		);
		expect(
			(await signIn("ana@example.com", "analyst-password-1")).status,
		).toBe(200);
	});

	it("rejects creating a user with a 129-character password", async () => {
		await expect(
			seedUser({
				name: "Ana",
				email: "ana@example.com",
				password: "a".repeat(129),
			}),
		).rejects.toThrow();
		expect(roleOf("ana@example.com")).toBeUndefined();
	});

	it("enables email and password with sign-up disabled", () => {
		expect(auth.options.emailAndPassword).toMatchObject({
			enabled: true,
			disableSignUp: true,
			minPasswordLength: 8,
			maxPasswordLength: 128,
		});
	});

	it("uses ORIGIN as the base URL", () => {
		expect(auth.options.baseURL).toBe(ORIGIN);
	});
});

describe("user role field", () => {
	it("defaults a new user's role to user", async () => {
		await seedUser({
			name: "Ursula",
			email: "ursula@example.com",
			password: "user-password-123",
		});
		expect(roleOf("ursula@example.com")).toBe("user");
	});

	it("does not let a user set their own role through update-user", async () => {
		await seedUser(
			{
				name: "Ursula",
				email: "ursula@example.com",
				password: "user-password-123",
			},
			"user",
		);
		const headers = await sessionHeaders(
			"ursula@example.com",
			"user-password-123",
		);

		await auth.handler(
			request("POST", "/update-user", { role: "admin" }, headers),
		);

		expect(roleOf("ursula@example.com")).toBe("user");
	});

	it("declares role as an optional, non-input string defaulting to user", () => {
		expect(auth.options.user?.additionalFields?.role).toEqual({
			type: "string",
			input: false,
			required: false,
			defaultValue: "user",
		});
	});
});

describe("admin plugin", () => {
	it.each(["admin", "user", "analyst", "modeller", "dataLoader"] as const)(
		"lets an admin create a user with role %s",
		async (role) => {
			const headers = await adminHeaders();
			await auth.api.createUser({
				headers,
				body: {
					name: "New",
					email: "new@example.com",
					password: "new-password-123",
					role,
				},
			});
			expect(roleOf("new@example.com")).toBe(role);
		},
	);

	it("rejects a role that is not configured", async () => {
		const headers = await adminHeaders();
		await expect(
			auth.api.createUser({
				headers,
				body: {
					name: "New",
					email: "new@example.com",
					password: "new-password-123",
					role: "superuser" as "user",
				},
			}),
		).rejects.toThrow();
		expect(roleOf("new@example.com")).toBeUndefined();
	});

	it("lets an admin list users", async () => {
		const headers = await adminHeaders();
		const res = await auth.handler(
			request("GET", "/admin/list-users", undefined, headers),
		);
		expect(res.status).toBe(200);
		const body = (await res.json()) as { total: number };
		expect(body.total).toBe(1);
	});

	it.each(["user", "analyst", "modeller", "dataLoader"] as const)(
		"does not let a %s list users",
		async (role) => {
			await seedUser(
				{
					name: role,
					email: "u@example.com",
					password: "u-password-123",
				},
				role,
			);
			const headers = await sessionHeaders(
				"u@example.com",
				"u-password-123",
			);
			const res = await auth.handler(
				request("GET", "/admin/list-users", undefined, headers),
			);
			expect(res.status).toBeGreaterThanOrEqual(400);
			expect(res.status).toBeLessThan(500);
		},
	);

	it("configures admin as the only admin role and user as the default role", () => {
		const options = pluginOptions("admin");
		expect(options.adminRoles).toEqual(["admin"]);
		expect(options.defaultRole).toBe("user");
		expect(options.roles).toEqual({
			admin,
			user,
			analyst,
			modeller,
			dataLoader,
		});
	});
});

describe("api-key plugin", () => {
	async function createKey(headers: Headers, body: Record<string, unknown>) {
		return auth.handler(request("POST", "/api-key/create", body, headers));
	}

	it("creates a named key with the lang3s-api-key- prefix", async () => {
		const headers = await adminHeaders();
		const res = await createKey(headers, { name: "ci" });
		expect(res.status).toBe(200);
		const key = (await res.json()) as { key: string; name: string };
		expect(key.name).toBe("ci");
		expect(key.key.startsWith("lang3s-api-key-")).toBe(true);
		expect(key.key.length).toBeGreaterThan("lang3s-api-key-".length);
	});

	it("accepts a name of 64 characters", async () => {
		const headers = await adminHeaders();
		const res = await createKey(headers, { name: "n".repeat(64) });
		expect(res.status).toBe(200);
	});

	it.each([
		["no name", {}],
		["an empty name", { name: "" }],
		["a 65-character name", { name: "n".repeat(65) }],
	])("rejects a key with %s", async (_label, body) => {
		const headers = await adminHeaders();
		const res = await createKey(headers, body);
		expect(res.status).toBeGreaterThanOrEqual(400);
		expect(res.status).toBeLessThan(500);
	});

	it("authenticates a request that sends the key in the lang3s-api-key header", async () => {
		const headers = await adminHeaders();
		const created = (await (
			await createKey(headers, { name: "ci" })
		).json()) as { key: string };

		const session = await auth.api.getSession({
			headers: new Headers({ "lang3s-api-key": created.key }),
		});

		expect(session?.user.email).toBe(ADMIN.email);
	});

	it("does not authenticate the key from the default x-api-key header", async () => {
		const headers = await adminHeaders();
		const created = (await (
			await createKey(headers, { name: "ci" })
		).json()) as { key: string };

		const session = await auth.api.getSession({
			headers: new Headers({ "x-api-key": created.key }),
		});

		expect(session).toBeNull();
	});

	it("does not rate-limit key use", async () => {
		const headers = await adminHeaders();
		const created = (await (
			await createKey(headers, { name: "ci" })
		).json()) as { key: string };
		const keyHeaders = new Headers({ "lang3s-api-key": created.key });

		for (let i = 0; i < 101; i++) {
			await auth.api.getSession({ headers: keyHeaders });
		}
		const session = await auth.api.getSession({ headers: keyHeaders });

		expect(session?.user.email).toBe(ADMIN.email);
	});
});

describe("plugin order", () => {
	it("registers sveltekit cookies as the last plugin", () => {
		const ids = (auth.options.plugins ?? []).map((p) => p.id);
		expect(ids).toEqual(["jwt", "api-key", "admin", "sveltekit-cookies"]);
	});
});
