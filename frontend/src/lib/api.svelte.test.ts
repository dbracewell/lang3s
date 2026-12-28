import "#lib/api.ts";
import { ApiClient } from "#lib/clients/core/sdk.gen.ts";
import { afterEach, expect, it, vi } from "vitest";

// Story 181-multi-host-auth, criterion 7: a relative PUBLIC_BACKEND_URL reaches the API at the address the page was
// opened at. This runs in a browser, because only there is a relative request URL resolved.

vi.mock("$app/env/public", () => ({ PUBLIC_BACKEND_URL: "/api/py" }));
vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: { token: async () => ({ data: { token: "test-token" } }) },
}));

afterEach(() => {
	vi.unstubAllGlobals();
});

it("sends API calls to /api/py on the page's own origin with the JWT", async () => {
	const fetchMock = vi.fn(async (_request: Request) =>
		Response.json({ exists: true }),
	);
	vi.stubGlobal("fetch", fetchMock);

	await ApiClient.__registry
		.get()
		.ontologyNameExists({ path: { name: "main" } });

	const request = fetchMock.mock.calls[0][0];
	expect(request.url).toBe(`${location.origin}/api/py/ontology/exists/main`);
	expect(request.headers.get("authorization")).toBe("Bearer test-token");
});
