import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import {
	Permissions,
	type Permission,
} from "#lib/features/auth/permissions.ts";
import type {
	CurrentUser,
	UserContext,
} from "#lib/features/auth/user-context.ts";
import { DeleteAllDocumentsSection } from "#lib/features/documents/index.ts";

// Story 101-admin-danger-zone.
//   criterion 2: a Danger section with a destructive "Delete all documents" button is shown only to users with the
//                `document:delete-all` permission. Users without it don't see the section.
//   criterion 3: clicking the button opens the confirmation dialog, which says that all documents, annotations,
//                topics and analytics data will be deleted and that this cannot be undone. Cancelling sends no
//                request.
//   criterion 4: confirming calls `documentsDeleteAll` (DELETE /documents) and disables the button while the request
//                runs. On success a toast shows the number of documents deleted and cached queries are invalidated.
//   criterion 5: a 409 shows "Can't delete while jobs or an analytics rebuild are running". Any other error shows a
//                generic failure toast and never the server's message.
//
// The user context is provided through Svelte's mount `context` option under the key `setUserContext` uses, so the
// real `getUserContext()` reads it. `fetch` is stubbed so the real generated client runs.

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

const USER_CONTEXT_KEY = Symbol.for("lang3s:user");

const SERVER_SECRET =
	"psycopg.errors: relation documents is locked by pid 4242";

type RecordedRequest = { method: string; path: string };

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
			if (request.method === "DELETE" && /\/documents$/.test(pathname)) {
				return deleteResponder();
			}
			return json({ detail: "Unexpected request", code: 500 }, 500);
		},
	);
	vi.stubGlobal("fetch", fetchMock);
}

const deleteAllRequests = () =>
	requests.filter(
		(r) => r.method === "DELETE" && /\/documents$/.test(r.path),
	);

const firstArgs = (mock: ReturnType<typeof vi.fn>) =>
	mock.mock.calls.map((call) => call[0]);

const allToastText = () =>
	JSON.stringify([
		...toastMock.success.mock.calls,
		...toastMock.error.mock.calls,
	]);

function userContext(permissions: readonly Permission[]): UserContext {
	return {
		current: {
			id: "user-1",
			name: "Test User",
			email: "test@example.com",
			role: "admin",
		} as unknown as CurrentUser,
		permissions,
		can: (permission) => permissions.includes(permission),
	};
}

const ADMIN_PERMISSIONS: readonly Permission[] = Permissions;
const MODELLER_PERMISSIONS: readonly Permission[] = [
	"project:create",
	"apiKey:create",
	"job:list",
	"job:create",
	"metadata:edit",
	"ontology:edit",
	"document:reannotate",
];
const DATA_LOADER_PERMISSIONS: readonly Permission[] = [
	"project:create",
	"job:list",
	"job:create",
	"document:reannotate",
];
const ANALYST_PERMISSIONS: readonly Permission[] = [
	"project:create",
	"project:share",
];
const ALL_BUT_DELETE_ALL: readonly Permission[] = Permissions.filter(
	(p) => p !== "document:delete-all",
);

let queryClient: QueryClient;

async function renderSection(permissions: readonly Permission[]) {
	queryClient = new QueryClient({
		defaultOptions: {
			queries: { retry: false },
			mutations: { retry: false },
		},
	});
	const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
	const screen = await render(
		DeleteAllDocumentsSection,
		{
			context: new Map([[USER_CONTEXT_KEY, userContext(permissions)]]),
		},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
	return { invalidateSpy, screen };
}

const deleteButton = () =>
	page.getByRole("button", { name: /Delete all documents/ });

async function clickDelete() {
	await deleteButton().click();
}

beforeEach(() => {
	toastMock.success.mockReset();
	toastMock.error.mockReset();
	confirmMock.mockReset();
	confirmMock.mockResolvedValue(true);
	deleteResponder = () => json({ deleted: 12 }, 200);
	stubFetch();
});

afterEach(() => {
	queryClient?.clear();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

describe("DeleteAllDocumentsSection visibility (criterion 2)", () => {
	it("criterion 2: users with document:delete-all see a Danger heading and the button", async () => {
		await renderSection(ADMIN_PERMISSIONS);

		await expect
			.element(page.getByRole("heading", { name: "Danger" }))
			.toBeVisible();
		await expect.element(deleteButton()).toBeVisible();
	});

	it("criterion 2: only document:delete-all is needed", async () => {
		await renderSection(["document:delete-all"]);

		await expect
			.element(page.getByRole("heading", { name: "Danger" }))
			.toBeVisible();
		await expect.element(deleteButton()).toBeVisible();
	});

	it("criterion 2: the button uses the destructive variant", async () => {
		await renderSection(ADMIN_PERMISSIONS);

		const element = deleteButton().element();
		expect(element.className).toContain("text-destructive");
		expect(element.className).toContain("bg-destructive/10");
	});

	it.each([
		["a plain user (no permissions)", [] as readonly Permission[]],
		["a modeller (document:reannotate only)", MODELLER_PERMISSIONS],
		["a dataLoader", DATA_LOADER_PERMISSIONS],
		["an analyst", ANALYST_PERMISSIONS],
		["every permission except document:delete-all", ALL_BUT_DELETE_ALL],
	])(
		"criterion 2: %s sees neither the section nor the button",
		async (_label, permissions) => {
			const { screen } = await renderSection(permissions);

			await expect.element(deleteButton()).not.toBeInTheDocument();
			await expect
				.element(page.getByRole("heading", { name: "Danger" }))
				.not.toBeInTheDocument();
			expect(screen.container.textContent?.trim()).toBe("");
		},
	);
});

describe("DeleteAllDocumentsSection confirmation (criterion 3)", () => {
	it("criterion 3: clicking opens the confirmation with the agreed wording", async () => {
		await renderSection(ADMIN_PERMISSIONS);
		await clickDelete();

		await vi.waitFor(() => expect(confirmMock).toHaveBeenCalledTimes(1));
		expect(confirmMock).toHaveBeenCalledWith(
			expect.objectContaining({
				title: "Delete all documents?",
				description:
					"All documents, annotations, topics and analytics data will be deleted. This cannot be undone.",
				confirmText: "Delete all",
				confirmVariant: "destructive",
			}),
		);
	});

	it("criterion 3: cancelling sends no request, shows no toast and invalidates nothing", async () => {
		confirmMock.mockResolvedValue(false);
		const { invalidateSpy } = await renderSection(ADMIN_PERMISSIONS);
		await clickDelete();

		await vi.waitFor(() => expect(confirmMock).toHaveBeenCalled());
		await new Promise((resolve) => setTimeout(resolve, 50));
		expect(requests).toHaveLength(0);
		expect(toastMock.success).not.toHaveBeenCalled();
		expect(toastMock.error).not.toHaveBeenCalled();
		expect(invalidateSpy).not.toHaveBeenCalled();
		await expect.element(deleteButton()).toBeEnabled();
	});
});

describe("DeleteAllDocumentsSection delete request (criterion 4)", () => {
	it("criterion 4: confirming sends exactly one DELETE /documents", async () => {
		await renderSection(ADMIN_PERMISSIONS);
		await clickDelete();

		await vi.waitFor(() => expect(deleteAllRequests()).toHaveLength(1));
		expect(requests).toHaveLength(1);
		expect(deleteAllRequests()[0]!.path).toMatch(/\/api\/py\/documents$/);
	});

	it("criterion 4: the button is disabled while the request runs and re-enabled after", async () => {
		let release!: (response: Response) => void;
		deleteResponder = () =>
			new Promise<Response>((resolve) => {
				release = resolve;
			});
		await renderSection(ADMIN_PERMISSIONS);
		await clickDelete();

		await vi.waitFor(() => expect(deleteAllRequests()).toHaveLength(1));
		await expect.element(deleteButton()).toBeDisabled();
		expect(toastMock.success).not.toHaveBeenCalled();

		release(json({ deleted: 3 }, 200));

		await vi.waitFor(() => expect(toastMock.success).toHaveBeenCalled());
		await expect.element(deleteButton()).toBeEnabled();
	});

	it.each([
		[0, "Deleted 0 documents"],
		[1, "Deleted 1 document"],
		[2, "Deleted 2 documents"],
		[1234, "Deleted 1234 documents"],
	])(
		"criterion 4: deleting %i shows the toast %j and invalidates every query",
		async (deleted, message) => {
			deleteResponder = () => json({ deleted }, 200);
			const { invalidateSpy } = await renderSection(ADMIN_PERMISSIONS);
			await clickDelete();

			await vi.waitFor(() =>
				expect(toastMock.success).toHaveBeenCalled(),
			);
			expect(firstArgs(toastMock.success)).toEqual([message]);
			expect(toastMock.error).not.toHaveBeenCalled();
			await vi.waitFor(() => expect(invalidateSpy).toHaveBeenCalled());
			// No filter: every cached query is invalidated.
			const filters = invalidateSpy.mock.calls[0]?.[0] as
				{ queryKey?: unknown; predicate?: unknown } | undefined;
			expect(filters?.queryKey).toBeUndefined();
			expect(filters?.predicate).toBeUndefined();
		},
	);
});

describe("DeleteAllDocumentsSection failures (criterion 5)", () => {
	it("criterion 5: a 409 shows the jobs-running message", async () => {
		deleteResponder = () => json({ detail: SERVER_SECRET, code: 409 }, 409);
		const { invalidateSpy } = await renderSection(ADMIN_PERMISSIONS);
		await clickDelete();

		await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
		expect(deleteAllRequests()).toHaveLength(1);
		expect(firstArgs(toastMock.error)).toEqual([
			"Can't delete while jobs or an analytics rebuild are running",
		]);
		expect(toastMock.success).not.toHaveBeenCalled();
		expect(invalidateSpy).not.toHaveBeenCalled();
		expect(allToastText()).not.toContain(SERVER_SECRET);
		await expect.element(deleteButton()).toBeEnabled();
	});

	it.each([
		["a JSON 500", () => json({ detail: SERVER_SECRET, code: 500 }, 500)],
		["a JSON 403", () => json({ detail: SERVER_SECRET, code: 403 }, 403)],
		[
			"a plain-text 500",
			() =>
				new Response(SERVER_SECRET, {
					status: 500,
					headers: { "Content-Type": "text/plain" },
				}),
		],
		[
			"a network failure",
			(): Response => {
				throw new TypeError(SERVER_SECRET);
			},
		],
	])(
		"criterion 5: %s shows the generic failure toast and never the server's message",
		async (_label, responder) => {
			deleteResponder = responder;
			const { invalidateSpy } = await renderSection(ADMIN_PERMISSIONS);
			await clickDelete();

			await vi.waitFor(() => expect(toastMock.error).toHaveBeenCalled());
			expect(deleteAllRequests()).toHaveLength(1);
			expect(firstArgs(toastMock.error)).toEqual([
				"Failed to delete documents",
			]);
			expect(toastMock.success).not.toHaveBeenCalled();
			expect(allToastText()).not.toContain(SERVER_SECRET);
			expect(allToastText()).not.toContain("psycopg");
			expect(invalidateSpy).not.toHaveBeenCalled();
			await expect.element(deleteButton()).toBeEnabled();
		},
	);
});
