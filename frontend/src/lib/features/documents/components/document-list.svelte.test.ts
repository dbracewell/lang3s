import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import type { Permission } from "#lib/features/auth/permissions.ts";
import type {
	CurrentUser,
	UserContext,
} from "#lib/features/auth/user-context.ts";
import { DocumentList } from "#lib/features/documents/index.ts";

// Story 063-reannotate-ui-action.
//   criterion 1: users with `document:reannotate` see a checkbox on each document row, "Reannotate selected"
//                (enabled only when at least one row is selected) and "Reannotate all". Users without the
//                permission see neither the checkboxes nor the buttons.
//   criterion 2: either button opens the confirmation dialog showing the selection count or the total.
//   criterion 3: confirming sends the selected IDs or `all: true`; on success the dialog closes, the selection
//                clears and a toast says the reannotation job started.
//   criterion 4: on a 409 the dialog stays open (and the selection is kept).
//   criterion 5: the component lives in the documents feature and is exported from its `index.ts` barrel.
//
// The user context is provided through Svelte's mount `context` option under the same key `setUserContext` uses,
// so the real `getUserContext()` reads it. `fetch` is stubbed so the real generated client runs.

const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));

vi.mock("svelte-sonner", async (importOriginal) => ({
	...(await importOriginal<typeof import("svelte-sonner")>()),
	toast: toastMock,
}));

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

// The key `setUserContext` registers under (`Symbol.for` makes it shareable across modules).
const USER_CONTEXT_KEY = Symbol.for("lang3s:user");

const DOCUMENTS = [
	{ id: "doc-1", title: "Alpha report", snippet: "Alpha snippet" },
	{ id: "doc-2", title: "Beta memo", snippet: "Beta snippet" },
	{ id: "doc-3", title: "Gamma notes", snippet: "Gamma snippet" },
];
const TOTAL = 57;

type RecordedRequest = { method: string; path: string; body: unknown };

let requests: RecordedRequest[] = [];
let reannotateResponder: () => Response | Promise<Response>;

function json(body: unknown, status: number): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

function acceptedJob() {
	return {
		id: 41,
		name: "Reannotate documents",
		status: "waiting",
		type_: "reannotation",
		user_id: "user-1",
		total: 2,
		completed: 0,
		failed: 0,
		created_at: "2026-12-01T10:00:00",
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
				request.method === "POST" &&
				pathname.endsWith("/documents/reannotate")
			) {
				return reannotateResponder();
			}
			return json({ detail: "Unexpected request", code: 500 }, 500);
		},
	);
	vi.stubGlobal("fetch", fetchMock);
}

const reannotateRequests = () =>
	requests.filter(
		(r) => r.method === "POST" && r.path.endsWith("/documents/reannotate"),
	);

function userContext(permissions: readonly Permission[]): UserContext {
	return {
		current: {
			id: "user-1",
			name: "Test User",
			email: "test@example.com",
			role: "dataLoader",
		} as unknown as CurrentUser,
		permissions,
		can: (permission) => permissions.includes(permission),
	};
}

let queryClient: QueryClient;

async function renderList(
	permissions: readonly Permission[],
	documents = DOCUMENTS,
	total = TOTAL,
	filtered?: boolean,
) {
	queryClient = new QueryClient({
		defaultOptions: {
			queries: { retry: false },
			mutations: { retry: false },
		},
	});
	await render(
		DocumentList,
		{
			props: { documents, total, filtered },
			context: new Map([[USER_CONTEXT_KEY, userContext(permissions)]]),
		},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
	await expect
		.element(page.getByText(documents[0]?.title ?? "", { exact: true }))
		.toBeVisible();
}

const ALLOWED: Permission[] = ["document:reannotate", "job:list"];
const DENIED: Permission[] = ["job:list", "metadata:edit", "ontology:edit"];

const checkbox = (title: string) =>
	page.getByRole("checkbox", { name: `Select ${title}`, exact: true });
const selectedButton = () =>
	page.getByRole("button", { name: "Reannotate selected", exact: true });
const allButton = () =>
	page.getByRole("button", { name: "Reannotate all", exact: true });
const dialog = () => page.getByRole("dialog");

async function chooseReason(label: string) {
	await dialog().getByLabelText("Reason").click();
	await page.getByRole("option", { name: label, exact: true }).click();
}

async function confirm() {
	await dialog()
		.getByRole("button", { name: /^(confirm|reannotate)$/i })
		.click();
}

async function waitForMutationsToSettle() {
	await vi.waitFor(() => expect(queryClient.isMutating()).toBe(0));
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 100));

beforeEach(() => {
	toastMock.success.mockReset();
	toastMock.error.mockReset();
	reannotateResponder = () => json(acceptedJob(), 202);
	stubFetch();
});

afterEach(() => {
	const inFlight = queryClient?.isMutating() ?? 0;
	queryClient?.clear();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
	expect(inFlight).toBe(0);
});

describe("DocumentList permission check (criterion 1)", () => {
	it("lists every document's title and snippet", async () => {
		await renderList(ALLOWED);
		for (const doc of DOCUMENTS) {
			await expect
				.element(page.getByText(doc.title, { exact: true }))
				.toBeVisible();
			await expect
				.element(page.getByText(doc.snippet, { exact: true }))
				.toBeVisible();
		}
	});

	it("with document:reannotate, shows an unchecked checkbox per row and both buttons", async () => {
		await renderList(ALLOWED);
		for (const doc of DOCUMENTS) {
			await expect.element(checkbox(doc.title)).toBeVisible();
			await expect.element(checkbox(doc.title)).not.toBeChecked();
		}
		expect(page.getByRole("checkbox").elements()).toHaveLength(
			DOCUMENTS.length,
		);
		await expect.element(selectedButton()).toBeVisible();
		await expect.element(allButton()).toBeVisible();
	});

	it("without document:reannotate, shows no checkboxes and neither button", async () => {
		await renderList(DENIED);
		await expect
			.element(page.getByText(DOCUMENTS[1]!.title, { exact: true }))
			.toBeVisible();
		expect(page.getByRole("checkbox").elements()).toHaveLength(0);
		expect(selectedButton().elements()).toHaveLength(0);
		expect(allButton().elements()).toHaveLength(0);
		expect(
			page.getByRole("button", { name: /reannotate/i }).elements(),
		).toHaveLength(0);
	});

	it("with no permissions at all, shows no reannotate controls", async () => {
		await renderList([]);
		expect(page.getByRole("checkbox").elements()).toHaveLength(0);
		expect(
			page.getByRole("button", { name: /reannotate/i }).elements(),
		).toHaveLength(0);
	});
});

describe("DocumentList buttons (criteria 1, 2)", () => {
	it("'Reannotate selected' is disabled until a row is selected; 'Reannotate all' is enabled", async () => {
		await renderList(ALLOWED);
		await expect.element(selectedButton()).toBeDisabled();
		await expect.element(allButton()).toBeEnabled();

		await checkbox("Beta memo").click();
		await expect.element(checkbox("Beta memo")).toBeChecked();
		await expect.element(selectedButton()).toBeEnabled();

		await checkbox("Beta memo").click();
		await expect.element(checkbox("Beta memo")).not.toBeChecked();
		await expect.element(selectedButton()).toBeDisabled();
	});

	it("'Reannotate selected' stays enabled while any row is still selected", async () => {
		await renderList(ALLOWED);
		await checkbox("Alpha report").click();
		await checkbox("Gamma notes").click();
		await checkbox("Alpha report").click();
		await expect.element(selectedButton()).toBeEnabled();
	});

	it("'Reannotate all' is enabled even with nothing selected", async () => {
		await renderList(ALLOWED);
		await expect.element(allButton()).toBeEnabled();
		await allButton().click();
		await expect.element(dialog()).toBeVisible();
	});

	it("'Reannotate all' is disabled when there are no documents, and clicking it opens no dialog", async () => {
		queryClient = new QueryClient({
			defaultOptions: {
				queries: { retry: false },
				mutations: { retry: false },
			},
		});
		await render(
			DocumentList,
			{
				props: { documents: [], total: 0 },
				context: new Map([[USER_CONTEXT_KEY, userContext(ALLOWED)]]),
			},
			{
				wrapper: QueryClientProvider,
				wrapperProps: { client: queryClient },
			},
		);
		await expect.element(allButton()).toBeVisible();
		await expect.element(allButton()).toBeDisabled();

		// A native click on a disabled button fires no handler; the locator click would wait for it to be enabled.
		(allButton().element() as HTMLButtonElement).click();
		await settle();
		expect(dialog().elements()).toHaveLength(0);
	});

	it("neither button opens a dialog until clicked", async () => {
		await renderList(ALLOWED);
		await settle();
		expect(dialog().elements()).toHaveLength(0);
	});

	it("'Reannotate selected' opens the dialog with the selection count", async () => {
		await renderList(ALLOWED);
		await checkbox("Alpha report").click();
		await checkbox("Gamma notes").click();
		await selectedButton().click();

		await expect.element(dialog()).toBeVisible();
		await expect
			.element(dialog().getByText(/\b2 documents\b/))
			.toBeVisible();
	});

	it("'Reannotate all' opens the dialog with the total, not the selection count", async () => {
		await renderList(ALLOWED);
		await checkbox("Alpha report").click();
		await allButton().click();

		await expect.element(dialog()).toBeVisible();
		await expect
			.element(dialog().getByText(new RegExp(`\\b${TOTAL} documents\\b`)))
			.toBeVisible();
	});
});

describe("DocumentList of filtered documents", () => {
	it("hides 'Reannotate all' and still reannotates the selection", async () => {
		await renderList(ALLOWED, DOCUMENTS, TOTAL, true);
		await expect.element(selectedButton()).toBeVisible();
		expect(allButton().elements()).toHaveLength(0);

		await checkbox("Beta memo").click();
		await selectedButton().click();
		await chooseReason("Other");
		await confirm();

		await vi.waitFor(() => expect(reannotateRequests()).toHaveLength(1));
		expect(reannotateRequests()[0]!.body).toMatchObject({
			document_ids: ["doc-2"],
		});
		await waitForMutationsToSettle();
	});
});

describe("DocumentList reannotation (criteria 3, 4)", () => {
	it("confirming 'Reannotate selected' sends the selected IDs, then closes the dialog and clears the selection", async () => {
		await renderList(ALLOWED);
		await checkbox("Alpha report").click();
		await checkbox("Gamma notes").click();
		await selectedButton().click();
		await chooseReason("Model upgrade");
		await dialog().getByLabelText("Note").fill("v2 weights");
		await confirm();

		await vi.waitFor(() => expect(reannotateRequests()).toHaveLength(1));
		const body = reannotateRequests()[0]!.body as {
			document_ids: string[];
		};
		expect(body).toEqual({
			document_ids: expect.arrayContaining(["doc-1", "doc-3"]),
			reason: "model_upgrade",
			note: "v2 weights",
		});
		expect(body.document_ids).toHaveLength(2);

		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		expect(toastMock.success.mock.calls[0]![0]).toMatch(
			/reannotation job started/i,
		);
		await expect.element(dialog()).not.toBeInTheDocument();
		for (const doc of DOCUMENTS) {
			await expect.element(checkbox(doc.title)).not.toBeChecked();
		}
		await expect.element(selectedButton()).toBeDisabled();
		await waitForMutationsToSettle();
	});

	it("confirming 'Reannotate all' sends all: true and no IDs", async () => {
		await renderList(ALLOWED);
		await allButton().click();
		await chooseReason("Ontology change");
		await dialog().getByLabelText("Note").fill("ontology v3");
		await confirm();

		await vi.waitFor(() => expect(reannotateRequests()).toHaveLength(1));
		expect(reannotateRequests()[0]!.body).toEqual({
			all: true,
			reason: "ontology_change",
			note: "ontology v3",
		});
		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		await expect.element(dialog()).not.toBeInTheDocument();
		await waitForMutationsToSettle();
	});

	it("a successful 'Reannotate all' also clears any selection", async () => {
		await renderList(ALLOWED);
		await checkbox("Beta memo").click();
		await allButton().click();
		await chooseReason("Other");
		await confirm();

		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		await expect.element(dialog()).not.toBeInTheDocument();
		await expect.element(checkbox("Beta memo")).not.toBeChecked();
		await expect.element(selectedButton()).toBeDisabled();
		await waitForMutationsToSettle();
	});

	it("a 409 keeps the dialog open and the selection", async () => {
		reannotateResponder = () =>
			json({ detail: "Reannotation already running", code: 409 }, 409);
		await renderList(ALLOWED);
		await checkbox("Beta memo").click();
		await selectedButton().click();
		await chooseReason("New model");
		await confirm();

		await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
		await waitForMutationsToSettle();
		expect(toastMock.error.mock.calls.map((c) => c[0])).toEqual([
			"A reannotation is already running.",
		]);
		expect(toastMock.success).not.toHaveBeenCalled();
		await expect.element(dialog()).toBeVisible();
		// The modal hides the rows from the accessibility tree; dismiss it before checking the selection.
		await userEvent.keyboard("{Escape}");
		await expect.element(dialog()).not.toBeInTheDocument();
		await expect.element(checkbox("Beta memo")).toBeChecked();
		await expect.element(selectedButton()).toBeEnabled();
	});

	it("a 500 keeps the dialog open and the selection", async () => {
		reannotateResponder = () => json({ detail: "boom", code: 500 }, 500);
		await renderList(ALLOWED);
		await checkbox("Alpha report").click();
		await selectedButton().click();
		await chooseReason("New model");
		await confirm();

		await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
		await waitForMutationsToSettle();
		expect(toastMock.success).not.toHaveBeenCalled();
		await expect.element(dialog()).toBeVisible();
		await userEvent.keyboard("{Escape}");
		await expect.element(dialog()).not.toBeInTheDocument();
		await expect.element(checkbox("Alpha report")).toBeChecked();
		await expect.element(selectedButton()).toBeEnabled();
	});
});
