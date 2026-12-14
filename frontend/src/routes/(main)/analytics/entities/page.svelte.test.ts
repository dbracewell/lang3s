import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render } from "vitest-browser-svelte";
import { page } from "vitest/browser";
import EntitiesPage from "./+page.svelte";

const navState = vi.hoisted(() => {
	let currentUrl = new URL("http://localhost/analytics/entities");
	const listeners = new Set<() => void>();
	return {
		get url() {
			return currentUrl;
		},
		listeners,
		setUrl(next: string) {
			currentUrl = new URL(next, "http://localhost/analytics/entities");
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

function stubFetch() {
	vi.stubGlobal(
		"fetch",
		vi.fn(async () => {
			return new Response(
				JSON.stringify({
					items: [
						{
							entity: "Alice",
							entity_type: "Person",
							mention_count: 3,
							sentence_count: 2,
							document_count: 1,
							mentions_per_document: 3,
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

async function renderPage() {
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	return render(
		EntitiesPage,
		{},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
}

describe("/analytics/entities page", () => {
	beforeEach(() => {
		navState.setUrl("http://localhost/analytics/entities");
		stubFetch();
	});

	afterEach(() => {
		queryClient?.clear();
		vi.unstubAllGlobals();
	});

	it("renders heading, tabs, and Entity List by default", async () => {
		await renderPage();

		await expect
			.element(page.getByRole("heading", { name: "Entities" }))
			.toBeVisible();
		await expect
			.element(page.getByRole("tab", { name: "Entity List" }))
			.toBeVisible();
		await expect
			.element(page.getByRole("tab", { name: "Topics" }))
			.toBeVisible();
		await expect
			.element(page.getByRole("tab", { name: "Metadata" }))
			.toBeVisible();
		await expect.element(page.getByText("Alice")).toBeVisible();
	});

	it("falls back to Entity List when ?tab= is invalid", async () => {
		navState.setUrl("http://localhost/analytics/entities?tab=bogus");
		await renderPage();

		await expect
			.element(page.getByRole("tab", { name: "Entity List" }))
			.toHaveAttribute("data-state", "active");
		await expect.element(page.getByText("Alice")).toBeVisible();
	});

	it("switches between Entity List, Topics, and Metadata tabs and updates URL search params", async () => {
		await renderPage();
		await expect.element(page.getByText("Alice")).toBeVisible();

		await page.getByRole("tab", { name: "Topics" }).click();
		await expect
			.element(page.getByText("Topics content goes here."))
			.toBeVisible();
		await vi.waitFor(() => {
			expect(navState.url.searchParams.get("tab")).toBe("topics");
		});

		await page.getByRole("tab", { name: "Metadata" }).click();
		await expect
			.element(page.getByText("Metadata content goes here."))
			.toBeVisible();
		await vi.waitFor(() => {
			expect(navState.url.searchParams.get("tab")).toBe("metadata");
		});
	});
});
