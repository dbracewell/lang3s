import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import JobsPage from "./+page.svelte";

// Story 095-job-tracker-page, criterion 2: `/system/jobs` shows the job table under the heading "Jobs".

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
			requestedPaths.push(
				`${request.method} ${new URL(request.url).pathname}`,
			);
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
			{},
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
