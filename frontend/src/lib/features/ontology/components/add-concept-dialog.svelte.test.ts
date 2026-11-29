import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import AddConceptDialog from "#lib/features/ontology/components/add-concept-dialog.svelte";

// Story 028-ontology-add-delete-concept, add side.
//   criterion 4: the dialog calls the regenerated API client (POST /ontology/concepts), not `stubs.ts`,
//                and refreshes the ontology queries after a successful add.
//   criterion 5: a failed save shows an error toast, not a success toast.
//   criterion 7: frontend tests cover the success and failure paths of the component.
//
// `fetch` is stubbed so the real generated client runs; the tests assert on the outgoing request.

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));

vi.mock("svelte-sonner", async (importOriginal) => ({
	...(await importOriginal<typeof import("svelte-sonner")>()),
	toast: toastMock,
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

type RecordedRequest = {
	method: string;
	path: string;
	body: unknown;
};

const PARENT_ID = 3;
const PARENT_PATH = "ALL.Entity";

let requests: RecordedRequest[] = [];
let createResponder: () => Response | Promise<Response>;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

function createdEntry(name: string, description: string) {
	return {
		id: 99,
		name,
		path: `${PARENT_PATH}.${name}`,
		description,
		color: "dodger-blue",
		parent_id: PARENT_ID,
		mappings: [],
		properties: {},
	};
}

function stubFetch() {
	requests = [];
	const fetchMock = vi.fn(
		async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const { pathname } = new URL(request.url);
			const text = await request.clone().text();
			requests.push({
				method: request.method,
				path: pathname,
				body: text ? JSON.parse(text) : undefined,
			});

			if (
				request.method === "GET" &&
				pathname.includes("/ontology/exists/")
			) {
				return json({ exists: false });
			}
			if (
				request.method === "POST" &&
				pathname.endsWith("/ontology/concepts")
			) {
				return createResponder();
			}
			return json({ detail: "Unexpected request", code: 500 }, 500);
		},
	);
	vi.stubGlobal("fetch", fetchMock);
}

const createRequests = () =>
	requests.filter(
		(r) => r.method === "POST" && r.path.endsWith("/ontology/concepts"),
	);

const firstArgs = (mock: ReturnType<typeof vi.fn>) =>
	mock.mock.calls.map((call) => call[0]);

let queryClient: QueryClient;

async function renderDialog() {
	queryClient = new QueryClient({
		defaultOptions: {
			queries: { retry: false },
			mutations: { retry: false },
		},
	});
	const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
	await render(
		AddConceptDialog,
		{ props: { parentId: PARENT_ID, parentPath: PARENT_PATH } },
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
	return { invalidateSpy };
}

async function openDialog() {
	await page.getByRole("button", { name: "Create concept" }).click();
	await expect.element(page.getByRole("dialog")).toBeVisible();
}

async function fillForm(name: string, description: string) {
	await page.getByLabelText("Concept Name").fill(name);
	// Moving focus to the description blurs the name field, which runs the uniqueness check.
	await page.getByLabelText("Concept Description").fill(description);
}

async function submit() {
	await page.getByRole("button", { name: "Create", exact: true }).click();
}

// Story 046-ontology-dialog-test-race, criterion 1: a test that started a create mutation waits for it to settle
// (its `onSuccess`/`onError` and the query invalidation have finished) before it ends. Call it only once the POST
// has been sent, since `isMutating()` is also 0 before the mutation starts.
async function waitForMutationsToSettle() {
	await vi.waitFor(() => expect(queryClient.isMutating()).toBe(0));
}

beforeEach(() => {
	toastMock.success.mockReset();
	toastMock.error.mockReset();
	// Story 046-ontology-dialog-test-race, criterion 1: the default create response is slightly delayed, like a real
	// backend under CI load, so a test that ends before its mutation settles is caught by the `afterEach` guard
	// every run instead of only when the timing happens to race.
	createResponder = async () => {
		await new Promise((resolve) => setTimeout(resolve, 100));
		return json(createdEntry("NewThing", "Some description"), 201);
	};
	stubFetch();
});

afterEach(() => {
	// Story 046-ontology-dialog-test-race, criterion 1: no test ends while a concept-create mutation it started is
	// still in flight, so its `onSuccess` (success toast) can never run after the next test's `beforeEach` reset.
	// Read the count before `clear()`, and assert after the cleanup so a failure here cannot skip it.
	const inFlight = queryClient?.isMutating() ?? 0;
	queryClient?.clear();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
	expect(inFlight).toBe(0);
});

describe("AddConceptDialog success path (criteria 4, 7)", () => {
	it("criterion 4: submitting a valid name sends POST /ontology/concepts with parent_id, name and description", async () => {
		await renderDialog();
		await openDialog();
		await fillForm("NewThing", "Some description");

		// The name check still runs on blur through the generated client.
		await vi.waitFor(() =>
			expect(
				requests.some(
					(r) =>
						r.method === "GET" &&
						r.path.endsWith("/ontology/exists/NewThing"),
				),
			).toBe(true),
		);

		await submit();

		await vi.waitFor(() => expect(createRequests()).toHaveLength(1));
		expect(createRequests()[0]!.body).toEqual({
			parent_id: PARENT_ID,
			name: "NewThing",
			description: "Some description",
		});
		await waitForMutationsToSettle();
	});

	it("criterion 4: a successful add shows a success toast, closes the dialog and invalidates the queries", async () => {
		const { invalidateSpy } = await renderDialog();
		await openDialog();
		await fillForm("NewThing", "Some description");
		await submit();

		// Story 046 criterion 2: this test's own POST is sent before the toast is checked, so a toast left over from
		// another test cannot satisfy it.
		await vi.waitFor(() => expect(createRequests()).toHaveLength(1));
		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		expect(createRequests()).toHaveLength(1);
		expect(toastMock.error).not.toHaveBeenCalled();
		await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
		await vi.waitFor(() => expect(invalidateSpy).toHaveBeenCalled());
		await waitForMutationsToSettle();
	});
});

describe("AddConceptDialog failure paths (criteria 5, 7)", () => {
	it("criterion 5: a 409 shows an error toast saying the name already exists and no success toast", async () => {
		createResponder = () =>
			json({ detail: "Concept name already exists", code: 409 }, 409);
		const { invalidateSpy } = await renderDialog();
		await openDialog();
		await fillForm("Person", "Duplicate");
		await submit();

		await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
		expect(createRequests()).toHaveLength(1);
		await waitForMutationsToSettle();
		expect(firstArgs(toastMock.error)).toContainEqual(
			expect.stringMatching(/already exists/i),
		);
		expect(toastMock.success).not.toHaveBeenCalled();
		expect(invalidateSpy).not.toHaveBeenCalled();
	});

	it("criterion 5: a 500 shows 'Failed to create new concept' and no success toast", async () => {
		createResponder = () =>
			json({ detail: "Internal Server Error", code: 500 }, 500);
		const { invalidateSpy } = await renderDialog();
		await openDialog();
		await fillForm("NewThing", "Some description");
		await submit();

		await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
		expect(createRequests()).toHaveLength(1);
		await waitForMutationsToSettle();
		expect(firstArgs(toastMock.error)).toContainEqual(
			expect.stringContaining("Failed to create new concept"),
		);
		expect(toastMock.success).not.toHaveBeenCalled();
		expect(invalidateSpy).not.toHaveBeenCalled();
	});

	it("criterion 5: a network failure shows 'Failed to create new concept' and no success toast", async () => {
		createResponder = () => {
			throw new TypeError("Failed to fetch");
		};
		const { invalidateSpy } = await renderDialog();
		await openDialog();
		await fillForm("NewThing", "Some description");
		await submit();

		await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
		expect(createRequests()).toHaveLength(1);
		await waitForMutationsToSettle();
		expect(firstArgs(toastMock.error)).toContainEqual(
			expect.stringContaining("Failed to create new concept"),
		);
		expect(toastMock.success).not.toHaveBeenCalled();
		expect(invalidateSpy).not.toHaveBeenCalled();
	});

	it("criterion 5: an invalid name shows a field error and sends no create request", async () => {
		await renderDialog();
		await openDialog();
		await fillForm("bad name!", "Some description");
		await submit();

		await expect.element(page.getByRole("alert")).toBeVisible();
		await expect
			.element(page.getByLabelText("Concept Name"))
			.toHaveAttribute("aria-invalid", "true");
		expect(createRequests()).toHaveLength(0);
		expect(toastMock.success).not.toHaveBeenCalled();
	});
});

// Review fixes: non-JSON error bodies reach `onError` as a raw string (the generated client throws the response text
// when it cannot parse JSON), so the error handler must not crash on them. Any non-409 failure shows the generic
// toast, never a success toast, and never refreshes the ontology queries.
describe("AddConceptDialog non-JSON and other error responses (criteria 5, 7)", () => {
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
			"a JSON 404",
			() => json({ detail: "Parent concept not found", code: 404 }, 404),
		],
		["a JSON 403", () => json({ detail: "Forbidden", code: 403 }, 403)],
	])(
		"criterion 5: %s shows 'Failed to create new concept', no success toast and no invalidation",
		async (_label, responder) => {
			createResponder = responder;
			const { invalidateSpy } = await renderDialog();
			await openDialog();
			await fillForm("NewThing", "Some description");
			await submit();

			await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
			expect(createRequests()).toHaveLength(1);
			await waitForMutationsToSettle();
			expect(firstArgs(toastMock.error)).toEqual([
				"Failed to create new concept",
			]);
			expect(toastMock.success).not.toHaveBeenCalled();
			expect(invalidateSpy).not.toHaveBeenCalled();
		},
	);
});

// Review fixes: the description is limited to 2000 characters (matching the backend's `OntologyConceptCreate`),
// and a too-long description is reported on the description field, not on the name field.
describe("AddConceptDialog description length (criteria 2, 5)", () => {
	const DESCRIPTION_TOO_LONG = "Description must be at most 2000 characters.";

	const fieldOf = (id: string) =>
		document.getElementById(id)?.closest('[data-slot="field"]');

	it("criterion 2: a 2000-character description sends the create request", async () => {
		await renderDialog();
		await openDialog();
		await fillForm("NewThing", "d".repeat(2000));
		await submit();

		await vi.waitFor(() => expect(createRequests()).toHaveLength(1));
		expect(createRequests()[0]!.body).toEqual({
			parent_id: PARENT_ID,
			name: "NewThing",
			description: "d".repeat(2000),
		});
		await waitForMutationsToSettle();
	});

	it("criterion 5: a 2001-character description shows a description field error and sends no create request", async () => {
		const { invalidateSpy } = await renderDialog();
		await openDialog();
		await fillForm("NewThing", "d".repeat(2001));
		await submit();

		await expect
			.element(page.getByText(DESCRIPTION_TOO_LONG))
			.toBeVisible();
		await expect
			.element(page.getByLabelText("Concept Description"))
			.toHaveAttribute("aria-invalid", "true");
		await expect
			.element(page.getByLabelText("Concept Name"))
			.not.toHaveAttribute("aria-invalid");

		const descriptionField = fieldOf("concept-description");
		const nameField = fieldOf("concept-name");
		expect(descriptionField).toBeTruthy();
		expect(nameField).toBeTruthy();
		expect(descriptionField!.textContent).toContain(DESCRIPTION_TOO_LONG);
		expect(nameField!.textContent).not.toContain(DESCRIPTION_TOO_LONG);

		// Give a stray mutation time to fire before asserting that none did.
		await new Promise((resolve) => setTimeout(resolve, 50));
		expect(createRequests()).toHaveLength(0);
		expect(toastMock.success).not.toHaveBeenCalled();
		expect(invalidateSpy).not.toHaveBeenCalled();
	});
});
