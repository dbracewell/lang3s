import { isRedirect } from "@sveltejs/kit";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as hooks from "./hooks.server.ts";

// Story 180-frontend-node-server, criteria 6 and 7: the `init` hook, which adapter-node awaits before it listens.
// The auth redirects and `handleError` of the same file are covered here too.

const mocks = vi.hoisted(() => ({
	env: { dev: false, building: false },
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
vi.mock("#lib/server/auth.ts", () => ({
	auth: { api: { getSession: mocks.getSession } },
	hasUsers: mocks.hasUsers,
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

beforeEach(() => {
	vi.restoreAllMocks();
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
		await init();
		expect(mocks.migrateAuthDatabase).not.toHaveBeenCalled();
		expect(mocks.registerShutdown).not.toHaveBeenCalled();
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

	async function handle(pathname: string) {
		const event = {
			url: new URL(`http://localhost${pathname}`),
			request: new Request(`http://localhost${pathname}`),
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
