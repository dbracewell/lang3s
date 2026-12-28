import { beforeAll, describe, expect, it, vi } from "vitest";

// `src/lib/server/auth.ts` refuses to start without a database path.

vi.mock("$app/env/private", () => ({
	AUTH_DATABASE_URL: "",
	BETTER_AUTH_SECRET: "test-secret-0123456789abcdef0123456789abcdef",
	ORIGIN: "http://localhost:5173",
	ALLOWED_ORIGINS: undefined,
	JWT_ISSUER: undefined,
	ADMIN_PASSPHRASE: "correct-horse-battery-staple",
}));

vi.mock("$app/server", () => ({ getRequestEvent: () => undefined }));

// The first import loads better-auth and better-sqlite3, which can take over 5s on a busy machine, so it runs here
// and not inside the test's time limit. The test asserts the rejection on its own fresh import.
beforeAll(async () => {
	await import("#lib/server/auth.ts").catch(() => undefined);
	vi.resetModules();
}, 60_000);

describe("auth module without AUTH_DATABASE_URL", () => {
	it("throws AUTH_DATABASE_URL is not set on import", async () => {
		await expect(import("#lib/server/auth.ts")).rejects.toThrow(
			new Error("AUTH_DATABASE_URL is not set"),
		);
	});
});
