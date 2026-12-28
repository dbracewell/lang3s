import type * as AuthModule from "#lib/server/auth.ts";
import { getMigrations } from "better-auth/db/migration";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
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

// Story 181-multi-host-auth: the real better-auth configuration in `src/lib/server/auth.ts` with several allowed
// origins, against a throwaway SQLite database. The tests set the request that is in flight.

const FIRST = "http://localhost";
const LAN = "http://192.168.1.20";
const DOMAIN = "https://lang3s.example.com";
const ORIGINS = [FIRST, LAN, DOMAIN];
const UNLISTED = "http://evil.example.com";

const state = vi.hoisted(() => ({
	file: "",
	issuer: undefined as string | undefined,
	ip: "127.0.0.1",
	getRequestEvent: (): unknown => undefined,
}));

vi.mock("$app/env/private", () => ({
	get AUTH_DATABASE_URL() {
		return state.file;
	},
	BETTER_AUTH_SECRET: "test-secret-0123456789abcdef0123456789abcdef",
	ORIGIN: "",
	ALLOWED_ORIGINS:
		"http://localhost, http://192.168.1.20, https://lang3s.example.com",
	get JWT_ISSUER() {
		return state.issuer;
	},
	ADMIN_PASSPHRASE: "correct-horse-battery-staple",
	ADDRESS_HEADER: undefined,
}));
vi.mock("$app/server", () => ({
	getRequestEvent: () => state.getRequestEvent(),
}));

const ADMIN = {
	name: "Admin",
	email: "admin@example.com",
	password: "admin-password-123",
};

let dir: string;
let module: typeof AuthModule;

/** Loads auth.ts with the current settings and a new database. */
async function load(): Promise<void> {
	module?.db.close();
	state.file = path.join(mkdtempSync(`${dir}/db-`), "auth.db");
	vi.resetModules();
	module = await import("#lib/server/auth.ts");
	const { runMigrations } = await getMigrations(module.auth.options);
	await runMigrations();
}

function requestAt(origin: string): void {
	const event = {
		url: new URL(origin),
		request: new Request(origin),
		cookies: { set: () => {} },
		getClientAddress: () => state.ip,
	};
	state.getRequestEvent = () => event;
}

/** Sends a better-auth request at `origin`, as the hook does while that request is in flight. */
function send(
	origin: string,
	route: string,
	{ cookie = "", body }: { cookie?: string; body?: unknown } = {},
): Promise<Response> {
	requestAt(origin);
	return module.auth.handler(
		new Request(`${origin}/api/auth${route}`, {
			method: body ? "POST" : "GET",
			headers: { origin, cookie, "content-type": "application/json" },
			body: body ? JSON.stringify(body) : undefined,
		}),
	);
}

async function signIn(origin: string, email = ADMIN.email) {
	const res = await send(origin, "/sign-in/email", {
		body: { email, password: ADMIN.password },
	});
	expect(res.status).toBe(200);
	const setCookie = res.headers
		.getSetCookie()
		.find((value) => value.includes("session_token="))!;
	return { setCookie, cookie: setCookie.split(";")[0] };
}

async function tokenClaims(origin: string): Promise<unknown> {
	const { cookie } = await signIn(origin);
	const res = await send(origin, "/token", { cookie });
	expect(res.status).toBe(200);
	const { token } = (await res.json()) as { token: string };
	return JSON.parse(
		Buffer.from(token.split(".")[1], "base64url").toString("utf8"),
	);
}

// The first import loads better-auth and better-sqlite3, which can take over 5s on a busy machine.
beforeAll(async () => {
	dir = mkdtempSync(path.join(tmpdir(), "lang3s-auth-origins-"));
	await load();
}, 60_000);

beforeEach(async () => {
	state.issuer = undefined;
	state.ip = "127.0.0.1";
	state.getRequestEvent = () => undefined;
	await load();
});

afterEach(() => {
	vi.restoreAllMocks();
});

afterAll(() => {
	module?.db.close();
	rmSync(dir, { recursive: true, force: true });
});

describe("the origin of the current request (criterion 1)", () => {
	it.each([
		[FIRST, FIRST, true],
		[LAN, LAN, true],
		[DOMAIN, DOMAIN, true],
		[UNLISTED, FIRST, false],
		["http://lang3s.example.com", FIRST, false],
		["http://localhost:8080", FIRST, false],
	])("%s is served as %s (allowed: %s)", (origin, served, allowed) => {
		requestAt(origin);
		expect(module.isAllowedOrigin(origin)).toBe(allowed);
		expect(module.currentOrigin()).toBe(served);
		expect(module.auth.options.baseURL).toBe(served);
	});

	it("is the first allowed origin outside a request", () => {
		expect(module.currentOrigin()).toBe(FIRST);
		state.getRequestEvent = () => {
			throw new Error("getRequestEvent called outside a request");
		};
		expect(module.currentOrigin()).toBe(FIRST);
	});

	// SvelteKit makes `event.url` throw while a remote `query` runs; `event.request.url` is still there.
	it("is known inside a remote query, where event.url cannot be read", () => {
		const event = {
			get url(): URL {
				throw new Error("url is not available in a query");
			},
			request: new Request(`${DOMAIN}/profile`),
		};
		state.getRequestEvent = () => event;
		expect(module.currentOrigin()).toBe(DOMAIN);
	});
});

describe("sign-in at each origin (criteria 1, 3, 4)", () => {
	beforeEach(async () => {
		await module.auth.api.createUser({ body: { ...ADMIN, role: "admin" } });
	});

	it.each([
		[FIRST, false],
		[LAN, false],
		[DOMAIN, true],
	])(
		"at %s sets a session cookie with Secure: %s",
		async (origin, secure) => {
			const { setCookie, cookie } = await signIn(origin);

			expect(/;\s*Secure/i.test(setCookie)).toBe(secure);
			requestAt(origin);
			const session = await module.auth.api.getSession({
				headers: new Headers({ cookie }),
			});
			expect(session?.user.email).toBe(ADMIN.email);
		},
	);

	// Each test loads auth.ts afresh, so its limiters start empty.
	it.each([
		["email", (_i: number) => ADMIN.email, (i: number) => `10.0.0.${i}`],
		["IP", (i: number) => `user${i}@example.com`, () => "10.0.0.1"],
	])(
		"counts failed sign-ins per %s across origins",
		async (_label, email, ip) => {
			const attempt = (i: number, origin: string, password: string) => {
				state.ip = ip(i);
				return send(origin, "/sign-in/email", {
					body: { email: i < 5 ? email(i) : ADMIN.email, password },
				});
			};
			for (let i = 0; i < 5; i++) {
				const origin = i % 2 ? LAN : FIRST;
				expect((await attempt(i, origin, "wrong-pass-1")).status).toBe(
					401,
				);
			}

			const refused = await attempt(5, DOMAIN, ADMIN.password);

			expect(refused.status).toBe(429);
			expect(refused.headers.getSetCookie()).toEqual([]);
		},
	);

	// The permission check reads the session with the cookie name of the request's origin.
	it("refuses an API key to a role without the permission at an HTTPS origin", async () => {
		await module.auth.api.createUser({
			body: { ...ADMIN, email: "user@example.com", role: "user" },
		});
		const { cookie } = await signIn(DOMAIN, "user@example.com");

		const res = await send(DOMAIN, "/api-key/create", {
			cookie,
			body: { name: "ci" },
		});

		expect(res.status).toBe(403);
	});

	it.each([
		["the first allowed origin by default", undefined, FIRST],
		["the first allowed origin when empty", "", FIRST],
		["JWT_ISSUER when set", "lang3s-install", "lang3s-install"],
	])(
		"issues JWTs from %s at every origin",
		async (_label, issuer, expected) => {
			state.issuer = issuer;
			await load();
			await module.auth.api.createUser({
				body: { ...ADMIN, role: "admin" },
			});
			for (const origin of ORIGINS) {
				expect(await tokenClaims(origin), origin).toMatchObject({
					iss: expected,
					aud: expected,
				});
			}
		},
	);
});

it("install signs the admin in with a callback to the current origin (criterion 1)", async () => {
	const { installAdmin } = await import("#lib/server/install.ts");
	requestAt(DOMAIN);
	const signInEmail = vi.spyOn(module.auth.api, "signInEmail");

	const result = await installAdmin({
		...ADMIN,
		passphrase: "correct-horse-battery-staple",
	});

	expect(result).toEqual({ ok: true });
	expect(signInEmail.mock.calls[0]?.[0]?.body?.callbackURL).toBe(DOMAIN);
});
