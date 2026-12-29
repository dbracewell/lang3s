import { isRedirect } from "@sveltejs/kit";
import { afterAll, beforeEach, describe, expect, it, vi } from "vitest";
import * as hooks from "./hooks.server.ts";

// Story 180-frontend-node-server, criteria 6 and 7: the `init` hook, which adapter-node awaits before it listens.
// The auth redirects and `handleError` of the same file are covered here too.

const mocks = vi.hoisted(() => ({
	env: { dev: false, building: false },
	settings: {} as Record<string, string | undefined>,
	authHandler: vi.fn(),
	getSession: vi.fn(),
	hasUsers: vi.fn(),
	migrateAuthDatabase: vi.fn(),
	registerShutdown: vi.fn(),
	svelteKitHandler: vi.fn(),
}));

vi.mock("$app/env", () => ({
	get dev() {
		return mocks.env.dev;
	},
	get building() {
		return mocks.env.building;
	},
}));
vi.mock("$app/env/private", () => ({
	get ALLOWED_ORIGINS() {
		return mocks.settings.ALLOWED_ORIGINS;
	},
	get ORIGIN() {
		return mocks.settings.ORIGIN;
	},
	get PROTOCOL_HEADER() {
		return mocks.settings.PROTOCOL_HEADER;
	},
}));
vi.mock("#lib/server/auth.ts", () => ({
	auth: {
		api: { getSession: mocks.getSession },
		handler: mocks.authHandler,
	},
	hasUsers: mocks.hasUsers,
	isAllowedOrigin: (origin: string) => origin === "https://listed.example",
}));
vi.mock("#lib/server/auth-migrate.ts", () => ({
	migrateAuthDatabase: mocks.migrateAuthDatabase,
}));
vi.mock("#lib/server/shutdown.ts", () => ({
	registerShutdown: mocks.registerShutdown,
}));
vi.mock("better-auth/svelte-kit", () => ({
	svelteKitHandler: mocks.svelteKitHandler,
}));

const SESSION = { session: { id: "s1" }, user: { id: "u1" } };

/** Sets the origin settings where the server may read them: SvelteKit's env module and the environment. */
function configure(settings: Record<string, string>) {
	mocks.settings = settings;
	for (const name of ["ALLOWED_ORIGINS", "ORIGIN", "PROTOCOL_HEADER"]) {
		vi.stubEnv(name, settings[name]);
	}
}

const ORIGIN = "http://localhost";
const ALLOWED_ORIGINS = "https://listed.example";

afterAll(() => vi.unstubAllEnvs());

beforeEach(() => {
	vi.restoreAllMocks();
	configure({ ORIGIN });
	mocks.authHandler.mockReset().mockResolvedValue("handled");
	mocks.env.dev = false;
	mocks.env.building = false;
	mocks.getSession.mockReset().mockResolvedValue(null);
	mocks.hasUsers.mockReset().mockReturnValue(true);
	mocks.migrateAuthDatabase.mockReset().mockResolvedValue(undefined);
	mocks.registerShutdown.mockReset();
	mocks.svelteKitHandler.mockReset().mockResolvedValue("handled");
	vi.spyOn(console, "error").mockImplementation(() => {});
});

describe("init", () => {
	const init = async () => hooks.init();
	const exit = () =>
		vi.spyOn(process, "exit").mockImplementation((() => {}) as never);

	it.each([
		["dev", { dev: true, building: false }],
		["building", { dev: false, building: true }],
	])("does nothing when %s", async (_label, env) => {
		Object.assign(mocks.env, env);
		// Settings that production refuses (story 181).
		configure({ ORIGIN, ALLOWED_ORIGINS });
		const exitSpy = exit();
		await init();
		expect(exitSpy).not.toHaveBeenCalled();
		expect(mocks.migrateAuthDatabase).not.toHaveBeenCalled();
		expect(mocks.registerShutdown).not.toHaveBeenCalled();
	});

	// Story 181-multi-host-auth, criterion 6.
	it.each([
		["ORIGIN", { ALLOWED_ORIGINS, ORIGIN, PROTOCOL_HEADER: "x-proto" }],
		["PROTOCOL_HEADER", { ALLOWED_ORIGINS }],
	])(
		"in production names %s and exits with code 1 when it conflicts with ALLOWED_ORIGINS",
		async (name, settings: Record<string, string>) => {
			configure(settings);
			// The real `process.exit` does not return.
			const exitSpy = vi.spyOn(process, "exit").mockImplementation(() => {
				throw new Error("exited");
			});

			await expect(init()).rejects.toThrow("exited");

			expect(exitSpy).toHaveBeenCalledWith(1);
			expect(String(vi.mocked(console.error).mock.calls[0][0])).toContain(
				name,
			);
			expect(mocks.migrateAuthDatabase).not.toHaveBeenCalled();
		},
	);

	it("in production starts with ALLOWED_ORIGINS and PROTOCOL_HEADER", async () => {
		const exitSpy = exit();
		configure({ ALLOWED_ORIGINS, PROTOCOL_HEADER: "x-proto" });
		await init();
		expect(exitSpy).not.toHaveBeenCalled();
		expect(mocks.registerShutdown).toHaveBeenCalledTimes(1);
	});

	it("in production waits for the migration and registers the shutdown", async () => {
		const exitSpy = exit();
		const migration = Promise.withResolvers<void>();
		mocks.migrateAuthDatabase.mockReturnValue(migration.promise);
		const done = vi.fn();

		const started = init().then(done);
		await new Promise((resolve) => setImmediate(resolve));
		expect(mocks.migrateAuthDatabase).toHaveBeenCalledTimes(1);
		expect(done).not.toHaveBeenCalled();

		migration.resolve();
		await started;
		expect(mocks.registerShutdown).toHaveBeenCalledTimes(1);
		expect(exitSpy).not.toHaveBeenCalled();
		expect(console.error).not.toHaveBeenCalled();
	});

	it("in production logs an error and exits with code 1 when the migration fails", async () => {
		const exitSpy = exit();
		mocks.migrateAuthDatabase.mockRejectedValue(
			new Error("file is not a database"),
		);

		await init();

		expect(exitSpy).toHaveBeenCalledWith(1);
		expect(console.error).toHaveBeenCalledTimes(1);
		expect(String(vi.mocked(console.error).mock.calls[0][0])).toMatch(
			/auth database/i,
		);
	});
});

describe("handle", () => {
	type HandleInput = Parameters<typeof hooks.handle>[0];

	async function handle(
		pathname: string,
		{ origin = "http://localhost", method = "GET" } = {},
	) {
		const event = {
			url: new URL(`${origin}${pathname}`),
			request: new Request(`${origin}${pathname}`, { method }),
			locals: {},
		} as unknown as HandleInput["event"];
		const input = { event, resolve: vi.fn() } as unknown as HandleInput;
		try {
			return { event, input, result: await hooks.handle(input) };
		} catch (error) {
			if (!isRedirect(error)) throw error;
			return {
				event,
				input,
				redirect: `${error.status} ${error.location}`,
			};
		}
	}

	it.each([
		["no users", "/", "302 /install"],
		["no users", "/auth", "302 /install"],
		["no users", "/install", undefined],
		["no users", "/api/verify", undefined],
		["signed out", "/", "302 /auth"],
		["signed out", "/install", "302 /auth"],
		["signed out", "/authors", "302 /auth"],
		["signed out", "/api/streams", "302 /auth"],
		["signed out", "/auth", undefined],
		["signed out", "/auth/reset", undefined],
		["signed out", "/api/auth/token", undefined],
		["signed out", "/api/stream", undefined],
		["signed out", "/api/verify", undefined],
		["signed out", "/demo", undefined],
		["signed in", "/", undefined],
		["signed in", "/auth", "302 /"],
		["signed in", "/install", "302 /"],
		["signed in", "/api/auth/token", undefined],
	])("with %s, %s redirects to %s", async (who, pathname, expected) => {
		mocks.hasUsers.mockReturnValue(who !== "no users");
		mocks.getSession.mockResolvedValue(
			who === "signed in" ? SESSION : null,
		);
		const { redirect, result } = await handle(pathname);
		expect(redirect).toBe(expected);
		expect(result).toBe(expected ? undefined : "handled");
	});

	it("puts the session of the request in locals", async () => {
		mocks.getSession.mockResolvedValue(SESSION);
		const { event, input } = await handle("/");
		expect(event.locals).toEqual(SESSION);
		expect(mocks.getSession).toHaveBeenCalledWith({
			headers: event.request.headers,
		});
		expect(mocks.svelteKitHandler).toHaveBeenCalledWith(
			expect.objectContaining({ ...input, building: false }),
		);
	});

	// Story 181-multi-host-auth, criteria 1, 2 and 8.
	it.each([
		["POST", "https://listed.example", true, 200],
		["POST", "http://listed.example", true, 403],
		["PUT", "https://other.example", true, 403],
		["PATCH", "https://other.example", true, 403],
		["DELETE", "https://other.example", true, 403],
		["GET", "https://other.example", true, 200],
		["HEAD", "https://other.example", true, 200],
		["OPTIONS", "https://other.example", true, 200],
		["POST", "https://other.example", false, 200],
	])(
		"%s at %s with ALLOWED_ORIGINS set: %s gives %i",
		async (method, origin, listed, status) => {
			if (listed) {
				configure({ ALLOWED_ORIGINS, PROTOCOL_HEADER: "x-proto" });
			}
			const ok = new Response("ok");
			mocks.svelteKitHandler.mockResolvedValue(ok);
			mocks.authHandler.mockResolvedValue(ok);

			const { result } = await handle("/api/auth/sign-in/email", {
				method,
				origin,
			});

			expect(result).toBeInstanceOf(Response);
			expect(result!.status).toBe(status);
			expect(result!.headers.has("set-cookie")).toBe(false);
			if (status === 403) {
				expect(mocks.getSession).not.toHaveBeenCalled();
				expect(mocks.svelteKitHandler).not.toHaveBeenCalled();
				expect(mocks.authHandler).not.toHaveBeenCalled();
			}
		},
	);

	// Story 181, criterion 4: better-auth's own SvelteKit handler skips requests at other addresses than its base URL.
	it("lets better-auth answer /api/auth at an internal address", async () => {
		configure({ ALLOWED_ORIGINS, PROTOCOL_HEADER: "x-proto" });
		const { event, result } = await handle("/api/auth/jwks", {
			origin: "http://lang3s_frontend:3000",
		});
		expect(result).toBe("handled");
		expect(mocks.authHandler).toHaveBeenCalledWith(event.request);
	});

	// Story 187-compose-stack, criterion 6: better-auth throws on an unknown API key, but /api/verify must still
	// answer and count the request.
	it("lets /api/verify answer when the session check fails", async () => {
		mocks.getSession.mockRejectedValue(new Error("Invalid API key"));
		expect((await handle("/api/verify")).result).toBe("handled");
	});

	it.each(["/", "/api/verified", "/api/auth/token", "/api/stream"])(
		"refuses %s when the session check fails",
		async (pathname) => {
			const error = new Error("Invalid API key");
			mocks.getSession.mockRejectedValue(error);
			await expect(handle(pathname)).rejects.toBe(error);
			expect(mocks.svelteKitHandler).not.toHaveBeenCalled();
			expect(mocks.authHandler).not.toHaveBeenCalled();
		},
	);

	it("does not redirect while building", async () => {
		mocks.env.building = true;
		expect((await handle("/")).redirect).toBeUndefined();
	});
});

describe("handleError", () => {
	const GENERIC = { message: "Unexpected Error" };
	const error = new Error("SQL: secret detail");

	it.each([
		["hides an error in production", false, error, GENERIC],
		[
			"shows an error in dev",
			true,
			error,
			{ message: error.message, stack: error.stack },
		],
		["hides a non-Error in dev", true, "text", GENERIC],
	])("%s", (_label, dev, thrown, expected) => {
		mocks.env.dev = dev;
		const input = { error: thrown } as unknown as Parameters<
			typeof hooks.handleError
		>[0];
		expect(hooks.handleError(input)).toEqual(expected);
		expect(console.error).toHaveBeenCalledTimes(1);
	});
});
