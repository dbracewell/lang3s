import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import type { Permission } from "#lib/features/auth/permissions.ts";
import type {
	CurrentUser,
	UserContext,
} from "#lib/features/auth/user-context.ts";
import JobsPage from "./+page.svelte";

// Story 095-job-tracker-page, criterion 2: `/system/jobs` shows the job table under the heading "Jobs".
// Story 152-annotate-upload-ui.
//   criterion 1: the page header shows an "Annotate" button only when the user has the `job:create` permission.
//   criterion 2: clicking the button opens the AnnotateDialog.
// The page now reads the user context, so every render provides it through Svelte's mount `context` option under
// the key `setUserContext` uses.

const USER_CONTEXT_KEY = Symbol.for("lang3s:user");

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

const navState = vi.hoisted(() => {
	let currentUrl = new URL("http://localhost/system/jobs");
	const listeners = new Set<() => void>();
	return {
		get url() {
			return currentUrl;
		},
		listeners,
		setUrl(next: string) {
			currentUrl = new URL(next, "http://localhost/system/jobs");
			window.history.replaceState(
				{},
				"",
				currentUrl.pathname + currentUrl.search,
			);
			for (const listener of listeners) {
				listener();
			}
		},
	};
});

vi.mock("#lib/workers/sse-client.svelte.ts", () => ({
	SSEStream: class {
		get status() {
			return "idle";
		}
		signIn() {}
		signOut() {}
	},
}));

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

vi.mock("$app/state", async () => {
	const { createSubscriber } = await import("svelte/reactivity");
	const subscribe = createSubscriber((update) => {
		navState.listeners.add(update);
		return () => navState.listeners.delete(update);
	});
	return {
		page: {
			get url() {
				subscribe();
				return navState.url;
			},
			state: {},
			shallow: undefined,
		},
	};
});

vi.mock("$app/navigation", () => ({
	goto: vi.fn(async (href: string | URL) => {
		navState.setUrl(String(href));
	}),
}));

let queryClient: QueryClient;
let requestedPaths: string[] = [];

function stubFetch() {
	requestedPaths = [];
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const { pathname } = new URL(request.url);
			requestedPaths.push(`${request.method} ${pathname}`);
			if (pathname.endsWith("/job/annotate/formats")) {
				return new Response(
					JSON.stringify([
						{
							format: "text",
							label: "Plain text",
							description: "Each .txt file becomes one document.",
							extensions: [".txt"],
							parameters: ["encoding"],
						},
					]),
					{
						status: 200,
						headers: { "Content-Type": "application/json" },
					},
				);
			}
			return new Response(
				JSON.stringify({
					items: [
						{
							id: 12,
							name: "Nightly annotation",
							status: "completed",
							type_: "annotation",
							user_id: "user-1",
							total: 3,
							completed: 3,
							failed: 0,
							created_at: "2026-12-01T09:59:00Z",
							started_at: "2026-12-01T10:00:00Z",
							completed_at: "2026-12-01T10:00:30Z",
							deleting: false,
						},
					],
					total: 1,
					total_pages: 1,
					next_cursor: null,
					previous_cursor: null,
				}),
				{
					status: 200,
					headers: { "Content-Type": "application/json" },
				},
			);
		}),
	);
}

describe("/system/jobs page (criterion 2)", () => {
	beforeEach(() => {
		navState.setUrl("http://localhost/system/jobs");
		stubFetch();
	});

	afterEach(() => {
		queryClient?.clear();
		vi.unstubAllGlobals();
	});

	it("renders the Jobs heading, subheading and the job table", async () => {
		queryClient = new QueryClient({
			defaultOptions: { queries: { retry: false } },
		});
		await render(
			JobsPage,
			{
				context: new Map([
					[USER_CONTEXT_KEY, userContext(["job:list"])],
				]),
			},
			{
				wrapper: QueryClientProvider,
				wrapperProps: { client: queryClient },
			},
		);

		await expect
			.element(page.getByRole("heading", { name: "Jobs", level: 1 }))
			.toBeVisible();
		await expect
			.element(page.getByText("View and manage jobs."))
			.toBeVisible();
		await expect
			.element(page.getByText("Nightly annotation"))
			.toBeVisible();
		await expect
			.element(page.getByRole("columnheader", { name: "Progress" }))
			.toBeVisible();
		expect(requestedPaths).toContain("GET /api/py/job");
	});
});

describe("/system/jobs Annotate button (story 152, criteria 1, 2)", () => {
	beforeEach(() => {
		navState.setUrl("http://localhost/system/jobs");
		stubFetch();
	});

	afterEach(() => {
		queryClient?.clear();
		vi.unstubAllGlobals();
	});

	async function renderPage(permissions: readonly Permission[]) {
		queryClient = new QueryClient({
			defaultOptions: { queries: { retry: false } },
		});
		await render(
			JobsPage,
			{
				context: new Map([
					[USER_CONTEXT_KEY, userContext(permissions)],
				]),
			},
			{
				wrapper: QueryClientProvider,
				wrapperProps: { client: queryClient },
			},
		);
		await expect
			.element(page.getByRole("heading", { name: "Jobs", level: 1 }))
			.toBeVisible();
	}

	const annotateButton = () =>
		page.getByRole("button", { name: "Annotate", exact: true });

	it.each([
		["only job:create", ["job:create"] as readonly Permission[]],
		[
			"a dataLoader",
			[
				"project:create",
				"job:list",
				"job:create",
				"document:reannotate",
			] as readonly Permission[],
		],
	])(
		"criterion 1: a user with %s sees the Annotate button",
		async (_label, permissions) => {
			await renderPage(permissions);
			await expect.element(annotateButton()).toBeVisible();
		},
	);

	it.each([
		["no permissions", [] as readonly Permission[]],
		["job:list only", ["job:list"] as readonly Permission[]],
		[
			"every job permission except job:create",
			["job:list", "job:get", "job:delete"] as readonly Permission[],
		],
	])(
		"criterion 1: a user with %s does not see the Annotate button",
		async (_label, permissions) => {
			await renderPage(permissions);
			await expect.element(annotateButton()).not.toBeInTheDocument();
		},
	);

	it("criterion 2: clicking Annotate opens the annotate dialog", async () => {
		await renderPage(["job:list", "job:create"]);
		await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();

		await annotateButton().click();

		const dialog = page.getByRole("dialog");
		await expect.element(dialog).toBeVisible();
		await expect
			.element(dialog.getByLabelText(/^files/i))
			.toBeInTheDocument();
		await expect
			.element(dialog.getByLabelText(/^file format/i))
			.toBeVisible();
		await vi.waitFor(() =>
			expect(requestedPaths).toContain(
				"GET /api/py/job/annotate/formats",
			),
		);
	});
});
