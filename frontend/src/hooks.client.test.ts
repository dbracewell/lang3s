import { afterEach, describe, expect, it, vi } from "vitest";

// Story 026-generic-client-errors, criteria 1 and 6: in production builds the client `handleError` returns the same
// fixed generic message as `hooks.server.ts`, never the error's own text. Dev builds may still show the message.
// `$app/env` is mocked so each test can choose dev or production.

const env = vi.hoisted(() => ({ dev: false }));

vi.mock("$app/env", () => ({
	get dev() {
		return env.dev;
	},
	building: false,
}));

const SECRET = "db password=sk_live_SECRET123";

type ClientErrorInput = Parameters<
	typeof import("./hooks.client.ts").handleError
>[0];

async function handle(error: unknown): Promise<unknown> {
	vi.resetModules();
	const { handleError } = await import("./hooks.client.ts");
	const input = {
		error,
		event: {},
		status: 500,
		message: "Internal Error",
	} as unknown as ClientErrorInput;
	return handleError(input);
}

describe("hooks.client handleError", () => {
	afterEach(() => {
		env.dev = false;
		vi.restoreAllMocks();
	});

	describe("in production (criterion 1)", () => {
		it.each([
			["an Error with a secret-looking message", new Error(SECRET)],
			["a TypeError", new TypeError(`cannot read ${SECRET}`)],
			["a thrown string", SECRET],
			["a thrown object", { message: SECRET }],
			["undefined", undefined],
		])("returns only the generic message for %s", async (_label, error) => {
			vi.spyOn(console, "error").mockImplementation(() => {});
			env.dev = false;

			const result = await handle(error);

			expect(result).toEqual({ message: "Unexpected Error" });
			expect(JSON.stringify(result)).not.toContain("sk_live");
		});

		it("matches the message hooks.server.ts returns", async () => {
			vi.spyOn(console, "error").mockImplementation(() => {});
			env.dev = false;
			vi.resetModules();
			vi.doMock("#lib/server/auth.ts", () => ({
				auth: { api: {} },
				hasUsers: () => true,
			}));
			// Imported by hooks.server.ts for its `init` hook; the real ones load the auth and Redis settings.
			vi.doMock("#lib/server/auth-migrate.ts", () => ({
				migrateAuthDatabase: vi.fn(),
			}));
			vi.doMock("#lib/server/shutdown.ts", () => ({
				registerShutdown: vi.fn(),
			}));
			vi.doMock("better-auth/svelte-kit", () => ({
				svelteKitHandler: vi.fn(),
			}));
			try {
				const server = await import("./hooks.server.ts");
				const serverResult = await server.handleError({
					error: new Error(SECRET),
				} as unknown as Parameters<typeof server.handleError>[0]);

				expect(await handle(new Error(SECRET))).toEqual(serverResult);
			} finally {
				vi.doUnmock("#lib/server/auth.ts");
				vi.doUnmock("#lib/server/auth-migrate.ts");
				vi.doUnmock("#lib/server/shutdown.ts");
				vi.doUnmock("better-auth/svelte-kit");
			}
		});
	});

	describe("in dev", () => {
		it("may still show the error's message", async () => {
			vi.spyOn(console, "error").mockImplementation(() => {});
			env.dev = true;

			const result = await handle(new Error("dev-visible detail"));

			expect(result).toMatchObject({ message: "dev-visible detail" });
		});
	});
});
