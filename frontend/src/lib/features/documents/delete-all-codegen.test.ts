import { describe, expect, it, vi } from "vitest";
import { documentsDeleteAllMutation } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
import { createClient, createConfig } from "#lib/clients/core/client/index.ts";
import { ApiClient } from "#lib/clients/core/sdk.gen.ts";
import { zDocumentsDeleteAllResponse2 } from "#lib/clients/core/zod.gen.ts";

// Story 101-admin-danger-zone, criterion 1: the generated API client is regenerated so it includes
// `documentsDeleteAll` from story 100 (DELETE /documents -> {deleted: number}).

describe("regenerated documentsDeleteAll client (criterion 1)", () => {
	it("exposes documentsDeleteAll on ApiClient and a TanStack mutation", () => {
		expect(typeof ApiClient.prototype.documentsDeleteAll).toBe("function");
		expect(typeof documentsDeleteAllMutation).toBe("function");
	});

	it("the mutation sends DELETE /documents and returns {deleted}", async () => {
		const fetchMock = vi.fn(
			async (input: RequestInfo | URL, init?: RequestInit) => {
				const request =
					input instanceof Request ? input : new Request(input, init);
				expect(request.method).toBe("DELETE");
				expect(new URL(request.url).pathname).toBe("/api/py/documents");
				return new Response(JSON.stringify({ deleted: 5 }), {
					status: 200,
					headers: { "Content-Type": "application/json" },
				});
			},
		);
		const client = createClient(
			createConfig({
				baseUrl: "http://backend.test/api/py",
				fetch: fetchMock,
			}),
		);
		new ApiClient({ client });

		const { mutationFn } = documentsDeleteAllMutation({ client });
		const result = await mutationFn!({}, {} as never);

		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(result).toEqual({ deleted: 5 });
	});

	it("validates the response shape as {deleted: number}", () => {
		expect(
			zDocumentsDeleteAllResponse2.safeParse({ deleted: 0 }).success,
		).toBe(true);
		expect(
			zDocumentsDeleteAllResponse2.safeParse({ deleted: "3" }).success,
		).toBe(false);
		expect(zDocumentsDeleteAllResponse2.safeParse({}).success).toBe(false);
	});
});
