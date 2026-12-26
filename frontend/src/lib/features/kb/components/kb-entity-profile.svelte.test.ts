import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { KbEntityProfileView } from "#lib/features/kb/index.ts";

const navState = vi.hoisted(() => {
	let currentUrl = new URL("http://localhost/kb/101");
	const listeners = new Set<() => void>();
	return {
		get url() {
			return currentUrl;
		},
		listeners,
		setUrl(next: string) {
			currentUrl = new URL(next, "http://localhost/");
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

const SERVER_SECRET = "traceback: postgres secret stack";
const XSS_SENTENCE = '<img src=x onerror="window.__xss=1">Acme acquired Beta.';

const PROFILE_PAYLOAD = {
	id: 101,
	canonical_name: "Acme Corp",
	ontology_path: "ALL.Entity.Abstract.Organization",
	ontology_name: "Organization",
	color: "AMBER",
	aliases: ["Acme", "ACME Inc."],
	mention_count: 14,
	document_count: 5,
	type_counts: { Organization: 14 },
	co_occurring_entities: [
		{
			id: 202,
			canonical_name: "Beta Labs",
			ontology_path: "ALL.Entity.Abstract.Organization",
			ontology_name: "Organization",
			color: "BLUE",
			shared_sentence_count: 4,
		},
	],
	linked_documents: [
		{
			document_id: "doc-1",
			title: "Q4 Earnings Report",
			mention_count: 6,
		},
	],
	sample_sentences: [
		{
			sentence_id: "sent-1",
			document_id: "doc-1",
			document_title: "Q4 Earnings Report",
			content: XSS_SENTENCE,
		},
	],
};

const EVENTS_PAYLOAD = {
	items: [
		{
			event_id: "evt-1",
			predicate: "acquired",
			event_type: "ALL.Event.Transfer",
			role: "agent",
			mention_id: "m-1",
			mention_text: "Acme Corp",
			sentence_id: "sent-1",
			sentence_content: "Acme Corp acquired Beta Labs.",
			document_id: "doc-1",
		},
	],
	total: 1,
	total_pages: 1,
	next_cursor: null,
	previous_cursor: null,
};

let profileResponder: () => Response | Promise<Response>;
let eventsResponder: (
	searchParams: URLSearchParams,
) => Response | Promise<Response>;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

function stubFetch() {
	const fetchMock = vi.fn(
		async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const url = new URL(request.url);
			if (/\/kb\/entities\/\d+\/events$/.test(url.pathname)) {
				return eventsResponder(url.searchParams);
			}
			if (/\/kb\/entities\/\d+$/.test(url.pathname)) {
				return profileResponder();
			}
			return json({ detail: "Unexpected request", code: 500 }, 500);
		},
	);
	vi.stubGlobal("fetch", fetchMock);
}

function renderProfile(kbId: number) {
	const queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	return render(
		KbEntityProfileView,
		{ props: { kbId } },
		{
			wrapper: QueryClientProvider,
			wrapperProps: { client: queryClient },
		},
	);
}

describe("KbEntityProfileView", () => {
	beforeEach(() => {
		navState.setUrl("http://localhost/kb/101");
		profileResponder = () => json(PROFILE_PAYLOAD);
		eventsResponder = () => json(EVENTS_PAYLOAD);
		stubFetch();
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it("renders entity header, co-occurring entities, linked documents, sanitized sentences, and events", async () => {
		renderProfile(101);

		await expect
			.element(page.getByRole("heading", { name: "Acme Corp" }))
			.toBeVisible();
		await expect
			.element(page.getByText("Organization").first())
			.toBeVisible();
		await expect.element(page.getByText("ACME Inc.")).toBeVisible();

		// Co-occurring entity links to /kb/202
		const coLink = page.getByRole("link", { name: /Beta Labs/i });
		await expect.element(coLink).toBeVisible();
		await expect.element(coLink).toHaveAttribute("href", "/kb/202");

		// Linked document links to /documents/doc-1
		const docLink = page
			.getByRole("link", {
				name: /Q4 Earnings Report/i,
			})
			.first();
		await expect.element(docLink).toBeVisible();
		await expect
			.element(docLink)
			.toHaveAttribute("href", "/documents/doc-1");

		// Sample sentence rendered as inert text (no <img> injected)
		await expect.element(page.getByText(XSS_SENTENCE)).toBeVisible();
		expect(document.querySelector("img[src='x']")).toBeNull();

		// Events tab/section shows entity events
		const eventsTab = page.getByRole("tab", { name: /events/i });
		await eventsTab.click();
		await expect
			.element(page.getByRole("cell", { name: "acquired", exact: true }))
			.toBeVisible();
		await expect
			.element(page.getByText("agent", { exact: true }))
			.toBeVisible();
	});

	it("links to all documents that mention the entity", async () => {
		renderProfile(101);

		await expect
			.element(
				page.getByRole("link", {
					name: "View all documents",
					exact: true,
				}),
			)
			.toHaveAttribute("href", "/documents?kb_id=101");
	});

	it("renders a clean 404 not-found state without exposing raw backend errors", async () => {
		profileResponder = () =>
			json({ code: 404, reason: SERVER_SECRET }, 404);
		renderProfile(9999);

		await expect.element(page.getByText(/entity not found/i)).toBeVisible();
		await expect
			.element(page.getByText(SERVER_SECRET))
			.not.toBeInTheDocument();
	});

	it("renders a generic error state on 500 without exposing raw backend errors", async () => {
		profileResponder = () =>
			json({ code: 500, reason: SERVER_SECRET }, 500);
		renderProfile(101);

		await expect
			.element(page.getByText(/failed to load entity profile/i))
			.toBeVisible();
		await expect
			.element(page.getByText(SERVER_SECRET))
			.not.toBeInTheDocument();
	});

	it("keeps the header card non-shrinking and collapses/expands long alias lists", async () => {
		const manyAliases = Array.from(
			{ length: 15 },
			(_, i) => `Alias ${i + 1}`,
		);
		profileResponder = () =>
			json({
				...PROFILE_PAYLOAD,
				aliases: manyAliases,
			});
		renderProfile(101);

		await expect
			.element(page.getByRole("heading", { name: "Acme Corp" }))
			.toBeVisible();

		const headerCard = document.querySelector(
			'[data-testid="kb-entity-header-card"]',
		);
		expect(headerCard).not.toBeNull();
		expect(headerCard?.className).toContain("shrink-0");

		// First 10 aliases visible, 11th+ collapsed by default
		await expect
			.element(page.getByText("Alias 10", { exact: true }))
			.toBeVisible();
		await expect
			.element(page.getByText("Alias 11", { exact: true }))
			.not.toBeInTheDocument();

		const showAllBtn = page.getByRole("button", {
			name: /show all 15 aliases/i,
		});
		await expect.element(showAllBtn).toBeVisible();
		await showAllBtn.click();

		await expect
			.element(page.getByText("Alias 15", { exact: true }))
			.toBeVisible();
		const showFewerBtn = page.getByRole("button", { name: /show fewer/i });
		await expect.element(showFewerBtn).toBeVisible();
		await showFewerBtn.click();

		await expect
			.element(page.getByText("Alias 15", { exact: true }))
			.not.toBeInTheDocument();
	});
});
