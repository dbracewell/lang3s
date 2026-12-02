import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import ReannotateDialog from "#lib/features/documents/components/reannotate-dialog.svelte";

// Story 063-reannotate-ui-action.
//   criterion 2: the confirmation dialog shows the number of documents, a required reason select (Model upgrade,
//                New model, Ontology change, Other) and an optional note limited to 500 characters by the zod schema.
//   criterion 3: confirming calls `documentsReannotate` (POST /documents/reannotate) through the generated mutation
//                options with either the selected IDs or `all: true`. On success the dialog closes and a toast says
//                the reannotation job started.
//   criterion 4: a 409 shows "A reannotation is already running."; any other failure shows a generic message, never
//                the response body. The dialog stays open in both cases.
//   criterion 5: browser tests mock the API and cover the dialog validation, success, 409 and other errors.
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

type RecordedRequest = { method: string; path: string; body: unknown };

const SECRET_DETAIL = "SECRET-internal-stack-trace-detail";
const CONFLICT_MESSAGE = "A reannotation is already running.";

const REASON_LABELS = {
	model_upgrade: "Model upgrade",
	new_model: "New model",
	ontology_change: "Ontology change",
	other: "Other",
} as const;

type Reason = keyof typeof REASON_LABELS;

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

const firstArgs = (mock: ReturnType<typeof vi.fn>) =>
	mock.mock.calls.map((call) => call[0]);

let queryClient: QueryClient;

type DialogProps = {
	open?: boolean;
	count: number;
	documentIds?: string[];
	all?: boolean;
	onSuccess?: () => void;
};

async function renderDialog(props: DialogProps) {
	queryClient = new QueryClient({
		defaultOptions: {
			queries: { retry: false },
			mutations: { retry: false },
		},
	});
	await render(
		ReannotateDialog,
		{ props: { open: true, ...props } },
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
	await expect.element(dialog()).toBeVisible();
}

const dialog = () => page.getByRole("dialog");

async function chooseReason(reason: Reason) {
	await dialog().getByLabelText("Reason").click();
	await page
		.getByRole("option", { name: REASON_LABELS[reason], exact: true })
		.click();
}

async function fillNote(note: string) {
	await dialog().getByLabelText("Note").fill(note);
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

describe("ReannotateDialog contents (criterion 2)", () => {
	it("shows the number of selected documents", async () => {
		await renderDialog({ count: 3, documentIds: ["a", "b", "c"] });
		await expect
			.element(dialog().getByText(/\b3 documents\b/))
			.toBeVisible();
	});

	it("shows the total for a whole-corpus reannotation", async () => {
		await renderDialog({ count: 57, all: true });
		await expect
			.element(dialog().getByText(/\b57 documents\b/))
			.toBeVisible();
	});

	it("uses the singular for a single document", async () => {
		await renderDialog({ count: 1, documentIds: ["a"] });
		await expect
			.element(dialog().getByText(/\b1 document\b/))
			.toBeVisible();
		await expect
			.element(dialog().getByText(/\b1 documents\b/))
			.not.toBeInTheDocument();
	});

	it("offers exactly the four reasons with their labels", async () => {
		await renderDialog({ count: 1, documentIds: ["a"] });
		await dialog().getByLabelText("Reason").click();
		for (const label of Object.values(REASON_LABELS)) {
			await expect
				.element(page.getByRole("option", { name: label, exact: true }))
				.toBeVisible();
		}
		expect(page.getByRole("option").elements()).toHaveLength(4);
	});

	it("has an optional note field", async () => {
		await renderDialog({ count: 1, documentIds: ["a"] });
		await expect.element(dialog().getByLabelText("Note")).toBeVisible();
	});

	it("renders nothing while closed", async () => {
		queryClient = new QueryClient();
		await render(
			ReannotateDialog,
			{ props: { open: false, count: 2, documentIds: ["a", "b"] } },
			{
				wrapper: QueryClientProvider,
				wrapperProps: { client: queryClient },
			},
		);
		await settle();
		expect(page.getByRole("dialog").elements()).toHaveLength(0);
	});
});

describe("ReannotateDialog validation (criteria 2, 5)", () => {
	it("a missing reason shows 'Reason is required.' and sends no request", async () => {
		const onSuccess = vi.fn();
		await renderDialog({ count: 2, documentIds: ["a", "b"], onSuccess });
		await fillNote("no reason given");
		await confirm();

		await expect
			.element(dialog().getByText("Reason is required."))
			.toBeVisible();
		await settle();
		expect(requests).toHaveLength(0);
		await expect.element(dialog()).toBeVisible();
		expect(onSuccess).not.toHaveBeenCalled();
		expect(toastMock.success).not.toHaveBeenCalled();
	});

	// The zod schema (not a `maxlength` attribute) enforces the limit, so a 501-character note can be typed in.
	it("a 501-character note shows the length message and sends no request", async () => {
		await renderDialog({ count: 2, documentIds: ["a", "b"] });
		await chooseReason("other");
		await fillNote("n".repeat(501));
		await confirm();

		await expect
			.element(dialog().getByText("Note must be at most 500 characters."))
			.toBeVisible();
		await settle();
		expect(requests).toHaveLength(0);
		await expect.element(dialog()).toBeVisible();
		expect(toastMock.success).not.toHaveBeenCalled();
	});

	it("a note of exactly 500 characters is sent", async () => {
		const note = "n".repeat(500);
		await renderDialog({ count: 1, documentIds: ["a"] });
		await chooseReason("other");
		await fillNote(note);
		await confirm();

		await vi.waitFor(() => expect(reannotateRequests()).toHaveLength(1));
		expect(reannotateRequests()[0]!.body).toEqual({
			document_ids: ["a"],
			reason: "other",
			note,
		});
		await waitForMutationsToSettle();
	});

	it("a note is optional", async () => {
		await renderDialog({ count: 1, documentIds: ["doc-1"] });
		await chooseReason("model_upgrade");
		await confirm();

		await vi.waitFor(() => expect(reannotateRequests()).toHaveLength(1));
		const body = reannotateRequests()[0]!.body as Record<string, unknown>;
		expect(body).toMatchObject({
			document_ids: ["doc-1"],
			reason: "model_upgrade",
		});
		expect(body.note ?? "").toBe("");
		expect(body).not.toHaveProperty("all");
		await waitForMutationsToSettle();
	});
});

describe("ReannotateDialog success (criteria 3, 5)", () => {
	it("sends the selected document IDs, reason and note to POST /documents/reannotate", async () => {
		await renderDialog({ count: 2, documentIds: ["doc-1", "doc-2"] });
		await chooseReason("new_model");
		await fillNote("New GLiNER checkpoint");
		await confirm();

		await vi.waitFor(() => expect(reannotateRequests()).toHaveLength(1));
		expect(requests).toHaveLength(1);
		expect(reannotateRequests()[0]!.body).toEqual({
			document_ids: ["doc-1", "doc-2"],
			reason: "new_model",
			note: "New GLiNER checkpoint",
		});
		await waitForMutationsToSettle();
	});

	it("sends all: true (and no IDs) for a whole-corpus reannotation", async () => {
		await renderDialog({ count: 57, all: true });
		await chooseReason("ontology_change");
		await fillNote("Ontology v2");
		await confirm();

		await vi.waitFor(() => expect(reannotateRequests()).toHaveLength(1));
		expect(reannotateRequests()[0]!.body).toEqual({
			all: true,
			reason: "ontology_change",
			note: "Ontology v2",
		});
		await waitForMutationsToSettle();
	});

	it.each(Object.keys(REASON_LABELS) as Reason[])(
		"sends the %s reason for its label",
		async (reason) => {
			await renderDialog({ count: 1, documentIds: ["doc-9"] });
			await chooseReason(reason);
			await fillNote("x");
			await confirm();

			await vi.waitFor(() =>
				expect(reannotateRequests()).toHaveLength(1),
			);
			expect(reannotateRequests()[0]!.body).toEqual({
				document_ids: ["doc-9"],
				reason,
				note: "x",
			});
			await waitForMutationsToSettle();
		},
	);

	it("a 202 shows a 'reannotation job started' toast, closes the dialog and calls onSuccess", async () => {
		const onSuccess = vi.fn();
		await renderDialog({
			count: 2,
			documentIds: ["doc-1", "doc-2"],
			onSuccess,
		});
		await chooseReason("model_upgrade");
		await confirm();

		await vi.waitFor(() => expect(reannotateRequests()).toHaveLength(1));
		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		expect(firstArgs(toastMock.success)).toEqual([
			expect.stringMatching(/reannotation job started/i),
		]);
		expect(toastMock.error).not.toHaveBeenCalled();
		await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
		expect(onSuccess).toHaveBeenCalledTimes(1);
		await waitForMutationsToSettle();
	});
});

describe("ReannotateDialog failures (criteria 4, 5)", () => {
	it("a 409 shows 'A reannotation is already running.' and keeps the dialog open", async () => {
		const onSuccess = vi.fn();
		reannotateResponder = () =>
			json({ detail: SECRET_DETAIL, code: 409 }, 409);
		await renderDialog({
			count: 2,
			documentIds: ["doc-1", "doc-2"],
			onSuccess,
		});
		await chooseReason("model_upgrade");
		await confirm();

		await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
		await waitForMutationsToSettle();
		expect(reannotateRequests()).toHaveLength(1);
		expect(firstArgs(toastMock.error)).toEqual([CONFLICT_MESSAGE]);
		expect(toastMock.success).not.toHaveBeenCalled();
		expect(onSuccess).not.toHaveBeenCalled();
		await expect.element(dialog()).toBeVisible();
	});

	it.each([
		["a JSON 500", () => json({ detail: SECRET_DETAIL, code: 500 }, 500)],
		["a JSON 403", () => json({ detail: SECRET_DETAIL, code: 403 }, 403)],
		[
			"a JSON 422",
			() =>
				json(
					{
						detail: [{ msg: SECRET_DETAIL, loc: ["body"] }],
						code: 422,
					},
					422,
				),
		],
		[
			"a plain-text 500",
			() =>
				new Response(SECRET_DETAIL, {
					status: 500,
					headers: { "Content-Type": "text/plain" },
				}),
		],
		[
			"a network failure",
			(): Response => {
				throw new TypeError(SECRET_DETAIL);
			},
		],
	])(
		"%s shows a generic error, never the response body, and keeps the dialog open",
		async (_label, responder) => {
			const onSuccess = vi.fn();
			reannotateResponder = responder;
			await renderDialog({
				count: 2,
				documentIds: ["doc-1", "doc-2"],
				onSuccess,
			});
			await chooseReason("other");
			await confirm();

			await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
			await waitForMutationsToSettle();
			expect(reannotateRequests()).toHaveLength(1);
			const messages = firstArgs(toastMock.error);
			expect(messages).toHaveLength(1);
			expect(typeof messages[0]).toBe("string");
			expect(messages[0]).not.toBe("");
			expect(messages[0]).not.toContain(SECRET_DETAIL);
			expect(messages[0]).not.toBe(CONFLICT_MESSAGE);
			expect(JSON.stringify(toastMock.error.mock.calls)).not.toContain(
				SECRET_DETAIL,
			);
			expect(toastMock.success).not.toHaveBeenCalled();
			expect(onSuccess).not.toHaveBeenCalled();
			await expect.element(dialog()).toBeVisible();
			await expect
				.element(dialog().getByText(SECRET_DETAIL))
				.not.toBeInTheDocument();
		},
	);

	it("all errors share one generic message", async () => {
		reannotateResponder = () => json({ detail: "first", code: 500 }, 500);
		await renderDialog({ count: 1, documentIds: ["doc-1"] });
		await chooseReason("other");
		await confirm();
		await vi.waitFor(() =>
			expect(toastMock.error).toHaveBeenCalledTimes(1),
		);
		await waitForMutationsToSettle();

		reannotateResponder = () => json({ detail: "second", code: 403 }, 403);
		await confirm();
		await vi.waitFor(() =>
			expect(toastMock.error).toHaveBeenCalledTimes(2),
		);
		await waitForMutationsToSettle();

		const [first, second] = firstArgs(toastMock.error);
		expect(first).toBe(second);
	});
});
