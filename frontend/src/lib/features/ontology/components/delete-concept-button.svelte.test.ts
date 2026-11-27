import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import DeleteConceptButton from "#lib/features/ontology/components/delete-concept-button.svelte";

// Story 028-ontology-add-delete-concept, delete side.
//   criterion 4: the button calls the regenerated API client (DELETE /ontology/concepts/{id}), not `stubs.ts`,
//                and refreshes the ontology queries after a successful delete.
//   criterion 5: a failed save shows an error toast, not a success toast.
//   criterion 7: frontend tests cover the success and failure paths of the component.
//
// `fetch` is stubbed so the real generated client runs; the tests assert on the outgoing request.

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
const confirmMock = vi.hoisted(() => vi.fn<() => Promise<boolean>>());

vi.mock("svelte-sonner", async (importOriginal) => ({
	...(await importOriginal<typeof import("svelte-sonner")>()),
	toast: toastMock,
}));

vi.mock("#lib/components/confirmation-dialog/index.ts", () => ({
	confirm: confirmMock,
}));

// `#lib/api.ts` reads the backend URL from SvelteKit's env module, which is not available in browser tests.
vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

// `#lib/api.ts` asks better-auth for a JWT before every request; keep that offline.
vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

type RecordedRequest = { method: string; path: string };

const NODE_ID = 7;

let requests: RecordedRequest[] = [];
let deleteResponder: () => Response | Promise<Response>;

function json(body: unknown, status: number): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

function stubFetch() {
	requests = [];
	const fetchMock = vi.fn(
		async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const { pathname } = new URL(request.url);
			requests.push({ method: request.method, path: pathname });

			if (
				request.method === "DELETE" &&
				/\/ontology\/concepts\/\d+$/.test(pathname)
			) {
				return deleteResponder();
			}
			return json({ detail: "Unexpected request", code: 500 }, 500);
		},
	);
	vi.stubGlobal("fetch", fetchMock);
}

const deleteRequests = () => requests.filter((r) => r.method === "DELETE");

const firstArgs = (mock: ReturnType<typeof vi.fn>) =>
	mock.mock.calls.map((call) => call[0]);

let queryClient: QueryClient;

async function renderButton() {
	queryClient = new QueryClient({
		defaultOptions: {
			queries: { retry: false },
			mutations: { retry: false },
		},
	});
	const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
	await render(
		DeleteConceptButton,
		{ props: { nodeId: NODE_ID } },
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
	return { invalidateSpy };
}

async function clickDelete() {
	await page.getByRole("button", { name: "Delete concept" }).click();
}

beforeEach(() => {
	toastMock.success.mockReset();
	toastMock.error.mockReset();
	confirmMock.mockReset();
	confirmMock.mockResolvedValue(true);
	deleteResponder = () => new Response(null, { status: 204 });
	stubFetch();
});

afterEach(() => {
	queryClient?.clear();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

describe("DeleteConceptButton success path (criteria 4, 7)", () => {
	it("criterion 4: confirming sends DELETE /ontology/concepts/{nodeId}", async () => {
		await renderButton();
		await clickDelete();

		await vi.waitFor(() => expect(deleteRequests()).toHaveLength(1));
		expect(confirmMock).toHaveBeenCalledTimes(1);
		expect(deleteRequests()[0]!.path).toMatch(
			new RegExp(`/ontology/concepts/${NODE_ID}$`),
		);
	});

	it("criterion 4: a 204 shows a success toast and invalidates the queries", async () => {
		const { invalidateSpy } = await renderButton();
		await clickDelete();

		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		expect(deleteRequests()).toHaveLength(1);
		expect(toastMock.error).not.toHaveBeenCalled();
		expect(invalidateSpy).toHaveBeenCalled();
	});

	it("criterion 4: cancelling the confirmation sends no request and shows no toast", async () => {
		confirmMock.mockResolvedValue(false);
		await renderButton();
		await clickDelete();

		await vi.waitFor(() => expect(confirmMock).toHaveBeenCalled());
		await new Promise((resolve) => setTimeout(resolve, 50));
		expect(requests).toHaveLength(0);
		expect(toastMock.success).not.toHaveBeenCalled();
		expect(toastMock.error).not.toHaveBeenCalled();
	});
});

describe("DeleteConceptButton failure paths (criteria 5, 7)", () => {
	it("criterion 5: a 409 shows an error toast saying the concept has child concepts and no success toast", async () => {
		deleteResponder = () =>
			json({ detail: "Concept has child concepts", code: 409 }, 409);
		const { invalidateSpy } = await renderButton();
		await clickDelete();

		await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
		expect(deleteRequests()).toHaveLength(1);
		expect(firstArgs(toastMock.error)).toContainEqual(
			expect.stringMatching(/child concepts/i),
		);
		expect(toastMock.success).not.toHaveBeenCalled();
		expect(invalidateSpy).not.toHaveBeenCalled();
	});

	it.each([
		[404, "Concept not found"],
		[500, "Internal Server Error"],
	])(
		"criterion 5: a %i shows 'Failed to delete concept' and no success toast",
		async (status, detail) => {
			deleteResponder = () => json({ detail, code: status }, status);
			const { invalidateSpy } = await renderButton();
			await clickDelete();

			await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
			expect(deleteRequests()).toHaveLength(1);
			expect(firstArgs(toastMock.error)).toContainEqual(
				expect.stringContaining("Failed to delete concept"),
			);
			expect(toastMock.success).not.toHaveBeenCalled();
			expect(invalidateSpy).not.toHaveBeenCalled();
		},
	);
});

// Review fixes: non-JSON error bodies reach `onError` as a raw string (the generated client throws the response text
// when it cannot parse JSON), and a network failure reaches it as a `TypeError`. The error handler must not crash on
// either. Any non-409 failure shows the generic toast, never a success toast, and never refreshes the queries.
describe("DeleteConceptButton non-JSON, network and other error responses (criteria 5, 7)", () => {
	it.each([
		[
			"a plain-text 500",
			() =>
				new Response("Internal Server Error", {
					status: 500,
					headers: { "Content-Type": "text/plain" },
				}),
		],
		[
			"an HTML 502",
			() =>
				new Response(
					"<html><body><h1>502 Bad Gateway</h1></body></html>",
					{
						status: 502,
						headers: { "Content-Type": "text/html" },
					},
				),
		],
		[
			"a network failure",
			(): Response => {
				throw new TypeError("Failed to fetch");
			},
		],
		["a JSON 403", () => json({ detail: "Forbidden", code: 403 }, 403)],
	])(
		"criterion 5: %s shows 'Failed to delete concept', no success toast and no invalidation",
		async (_label, responder) => {
			deleteResponder = responder;
			const { invalidateSpy } = await renderButton();
			await clickDelete();

			await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
			expect(deleteRequests()).toHaveLength(1);
			expect(firstArgs(toastMock.error)).toEqual([
				"Failed to delete concept",
			]);
			expect(toastMock.success).not.toHaveBeenCalled();
			expect(invalidateSpy).not.toHaveBeenCalled();
		},
	);
});
