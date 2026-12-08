import { describe, expect, it, vi } from "vitest";

vi.mock("$app/env/private", () => ({
	ORIGIN: "http://localhost:5173",
}));

vi.mock("#lib/server/auth.ts", () => ({
	auth: { api: { getSession: vi.fn(() => new Promise(() => {})) } },
}));

vi.mock("#lib/server/redis-events.ts", () => ({
	ensureRedisEventSubscriber: vi.fn(),
}));

describe("/api/stream route methods", () => {
	it("exposes GET and OPTIONS without a POST callback endpoint", async () => {
		const route = await import("./+server.ts");

		expect(typeof route.GET).toBe("function");
		expect(typeof route.OPTIONS).toBe("function");
		expect("POST" in route).toBe(false);
	});
});
