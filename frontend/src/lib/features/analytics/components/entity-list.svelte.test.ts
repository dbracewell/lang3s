import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import EntityList from "#lib/features/analytics/components/entity-list.svelte";
import {
	DEFAULT_ENTITY_TYPES,
	PAGE_SIZE,
} from "#lib/features/common/constants.ts";

const navState = vi.hoisted(() => {
	let currentUrl = new URL("http://localhost/");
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

const ENTITY_COUNTS_PATH = "/api/py/analytics/entity_counts";
const ONTOLOGY_PATH = "/api/py/ontology";

const ONTOLOGY_PAYLOAD = {
	paths: [
		"ALL",
		"ALL.Entity",
		"ALL.Entity.Physical",
		"ALL.Entity.Physical.Person",
		"ALL.Entity.Abstract",
		"ALL.Entity.Abstract.Social_And_Collective",
	],
	nodes: {
		ALL: {
			id: 1,
			name: "ALL",
			path: "ALL",
			description: "Root",
			color: "RED",
			parent_id: null,
			mappings: [],
			properties: {},
		},
		"ALL.Entity": {
			id: 2,
			name: "Entity",
			path: "ALL.Entity",
			description: "Entities",
			color: "BLUE",
			parent_id: 1,
			mappings: [],
			properties: {},
		},
		"ALL.Entity.Physical": {
			id: 3,
			name: "Physical",
			path: "ALL.Entity.Physical",
			description: "Physical entities",
			color: "GREEN",
			parent_id: 2,
			mappings: [],
			properties: {},
		},
		"ALL.Entity.Physical.Person": {
			id: 4,
			name: "Person",
			path: "ALL.Entity.Physical.Person",
			description: "People",
			color: "PURPLE",
			parent_id: 3,
			mappings: [],
			properties: {},
		},
		"ALL.Entity.Abstract": {
			id: 5,
			name: "Abstract",
			path: "ALL.Entity.Abstract",
			description: "Abstract entities",
			color: "YELLOW",
			parent_id: 2,
			mappings: [],
			properties: {},
		},
		"ALL.Entity.Abstract.Social_And_Collective": {
			id: 6,
			name: "Social_And_Collective",
			path: "ALL.Entity.Abstract.Social_And_Collective",
			description: "Social and collective entities",
			color: "ORANGE",
			parent_id: 5,
			mappings: [],
			properties: {},
		},
	},
};

type EntityItem = {
	entity: string;
	entity_type: string;
	mention_count: number;
	sentence_count: number;
	document_count: number;
	mentions_per_document: number;
};

let entityRequests: URL[] = [];
let ontologyRequests: URL[] = [];
let otherRequests: string[] = [];
let responder: (url: URL) => Response | Promise<Response>;
let ontologyResponder: (url: URL) => Response | Promise<Response>;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

function pageOf(
	items: EntityItem[],
	{
		total = items.length,
		total_pages = items.length ? 1 : 0,
		next_cursor = null as number | null,
		previous_cursor = null as number | null,
	} = {},
) {
	return { items, total, total_pages, next_cursor, previous_cursor };
}

const DEFAULT_ITEMS: EntityItem[] = [
	{
		entity: "Barack Obama",
		entity_type: "Person",
		mention_count: 12,
		sentence_count: 8,
		document_count: 3,
		mentions_per_document: 4,
	},
	{
		entity: "Acme Corp",
		entity_type: "Organization",
		mention_count: 5,
		sentence_count: 4,
		document_count: 3,
		mentions_per_document: 1.6666666,
	},
];

function pagedResponder(url: URL): Response {
	const cursor = Number(url.searchParams.get("cursor") ?? "1");
	return json(
		pageOf(
			[
				{
					entity: `entity-${cursor}`,
					entity_type: "Person",
					mention_count: cursor * 10,
					sentence_count: cursor * 5,
					document_count: cursor,
					mentions_per_document: 10,
				},
			],
			{
				total: 3,
				total_pages: 3,
				next_cursor: cursor < 3 ? cursor + 1 : null,
				previous_cursor: cursor > 1 ? cursor - 1 : null,
			},
		),
	);
}

function stubFetch() {
	entityRequests = [];
	ontologyRequests = [];
	otherRequests = [];
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const url = new URL(request.url);
			if (
				request.method === "GET" &&
				url.pathname === ENTITY_COUNTS_PATH
			) {
				entityRequests.push(url);
				return responder(url);
			}
			if (request.method === "GET" && url.pathname === ONTOLOGY_PATH) {
				ontologyRequests.push(url);
				return ontologyResponder(url);
			}
			otherRequests.push(`${request.method} ${url.pathname}`);
			return json({ detail: "Unexpected request", code: 500 }, 500);
		}),
	);
}

const lastRequest = () => entityRequests[entityRequests.length - 1]!;

let queryClient: QueryClient;

async function renderEntityList() {
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	return render(
		EntityList,
		{},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
}

const previousButton = () => page.getByRole("button", { name: "Previous" });
const nextButton = () => page.getByRole("button", { name: "Next" });

describe("EntityList", () => {
	beforeEach(() => {
		navState.setUrl("http://localhost/");
		responder = () => json(pageOf(DEFAULT_ITEMS));
		ontologyResponder = () => json(structuredClone(ONTOLOGY_PAYLOAD));
		stubFetch();
	});

	afterEach(() => {
		queryClient?.clear();
		vi.unstubAllGlobals();
	});

	it("shows loading skeletons while the entity counts query is pending", async () => {
		let resolveFetch: ((res: Response) => void) | undefined;
		responder = () =>
			new Promise<Response>((resolve) => {
				resolveFetch = resolve;
			});

		await renderEntityList();
		await vi.waitFor(() => {
			expect(
				document.querySelectorAll('[data-slot="skeleton"]'),
			).toHaveLength(PAGE_SIZE + 2);
			expect(resolveFetch).toBeTypeOf("function");
		});

		resolveFetch!(json(pageOf(DEFAULT_ITEMS)));
		await expect.element(page.getByText("Barack Obama")).toBeVisible();
		expect(
			document.querySelectorAll('[data-slot="skeleton"]'),
		).toHaveLength(0);
	});

	it("queries GET /analytics/entity_counts with defaults and renders formatted counts", async () => {
		await renderEntityList();

		await expect.element(page.getByText("Barack Obama")).toBeVisible();
		await expect.element(page.getByText("Person")).toBeVisible();
		await expect.element(page.getByText("12")).toBeVisible();
		await expect.element(page.getByText("Acme Corp")).toBeVisible();
		await expect.element(page.getByText("1.6667")).toBeVisible();

		expect(otherRequests).toEqual([]);
		expect(ontologyRequests.length).toBeGreaterThanOrEqual(1);
		expect(entityRequests.length).toBeGreaterThanOrEqual(1);
		const url = lastRequest();
		expect(url.searchParams.get("cursor")).toBe("1");
		expect(url.searchParams.get("limit")).toBe("20");
		expect(url.searchParams.get("order_by")).toBe("mention_count");
		expect(url.searchParams.getAll("nodes")).toEqual(DEFAULT_ENTITY_TYPES);
	});

	it("renders active sort header as text and allows sorting by other metrics", async () => {
		await renderEntityList();
		await expect.element(page.getByText("Barack Obama")).toBeVisible();

		await expect
			.element(page.getByRole("button", { name: "Mention Count" }))
			.not.toBeInTheDocument();
		await expect
			.element(page.getByRole("button", { name: "Document Count" }))
			.toBeVisible();

		await page.getByRole("button", { name: "Document Count" }).click();

		await vi.waitFor(() => {
			expect(lastRequest().searchParams.get("order_by")).toBe(
				"document_count",
			);
			expect(lastRequest().searchParams.get("cursor")).toBe("1");
		});
		await expect
			.element(page.getByRole("button", { name: "Document Count" }))
			.not.toBeInTheDocument();
		await expect
			.element(page.getByRole("button", { name: "Mention Count" }))
			.toBeVisible();
	});

	it("supports Previous/Next pagination and resets cursor to 1 when changing sort order", async () => {
		responder = pagedResponder;
		await renderEntityList();

		await expect.element(page.getByText("entity-1")).toBeVisible();
		await expect
			.element(page.getByText("Page 1 of 3 (3 total)"))
			.toBeVisible();
		await expect.element(previousButton()).toBeDisabled();
		await expect.element(nextButton()).toBeEnabled();

		await nextButton().click();
		await expect.element(page.getByText("entity-2")).toBeVisible();
		await expect
			.element(page.getByText("Page 2 of 3 (3 total)"))
			.toBeVisible();
		expect(lastRequest().searchParams.get("cursor")).toBe("2");

		await previousButton().click();
		await expect.element(page.getByText("entity-1")).toBeVisible();
		expect(lastRequest().searchParams.get("cursor")).toBe("1");

		await nextButton().click();
		await expect.element(page.getByText("entity-2")).toBeVisible();
		expect(lastRequest().searchParams.get("cursor")).toBe("2");

		await page.getByRole("button", { name: "Sentence Count" }).click();
		await vi.waitFor(() => {
			const url = lastRequest();
			expect(url.searchParams.get("order_by")).toBe("sentence_count");
			expect(url.searchParams.get("cursor")).toBe("1");
		});
		await expect
			.element(page.getByText("Page 1 of 3 (3 total)"))
			.toBeVisible();
	});

	it("falls back to default cursor and order_by when URL params are invalid", async () => {
		navState.setUrl("http://localhost/?cursor=0&order_by=bogus");
		await renderEntityList();

		await expect.element(page.getByText("Barack Obama")).toBeVisible();
		const url = lastRequest();
		expect(url.searchParams.get("cursor")).toBe("1");
		expect(url.searchParams.get("order_by")).toBe("mention_count");
	});

	it("renders empty state and generic error alerts without leaking server messages", async () => {
		responder = () => json(pageOf([]));
		await renderEntityList();
		await expect
			.element(page.getByText("No analytics results matched your query."))
			.toBeVisible();

		responder = () => json({ detail: "psql secret leak", code: 500 }, 500);
		navState.setUrl("http://localhost/?order_by=sentence_count");
		await expect
			.element(page.getByRole("alert"))
			.toHaveTextContent("Failed to load entities.");
		await expect
			.element(page.getByText("psql secret leak"))
			.not.toBeInTheDocument();

		responder = () =>
			json({ detail: "Ontology node not found", code: 404 }, 404);
		navState.setUrl("http://localhost/?order_by=document_count");
		await expect
			.element(page.getByText("No ontology node key has that name."))
			.toBeVisible();
	});

	it("escapes entity and entity_type strings as plain text", async () => {
		responder = () =>
			json(
				pageOf([
					{
						entity: "<script>alert(1)</script>",
						entity_type: "<b>Type</b>",
						mention_count: 1,
						sentence_count: 1,
						document_count: 1,
						mentions_per_document: 1,
					},
				]),
			);
		await renderEntityList();
		await expect
			.element(page.getByText("<script>alert(1)</script>"))
			.toBeVisible();
		await expect.element(page.getByText("<b>Type</b>")).toBeVisible();
	});

	it("filters invalid URL nodes against the loaded ontology in the Type selector", async () => {
		navState.setUrl(
			`http://localhost/?nodes=${encodeURIComponent(
				JSON.stringify([
					"ALL.Entity.Physical",
					"ALL.Entity.DoesNotExist",
				]),
			)}`,
		);
		await renderEntityList();
		await expect.element(page.getByText("Barack Obama")).toBeVisible();
		await vi.waitFor(() => {
			expect(ontologyRequests.length).toBeGreaterThanOrEqual(1);
		});

		await page.getByRole("button", { name: "Type" }).click();
		await expect
			.element(page.getByText("Selected Entity Types"))
			.toBeVisible();
		await expect.element(page.getByText("Physical")).toBeVisible();
		await expect
			.element(page.getByText("Social_And_Collective"))
			.not.toBeInTheDocument();
		await expect
			.element(page.getByText("DoesNotExist"))
			.not.toBeInTheDocument();
	});

	it("updates URL nodes and re-queries entity_counts when types are changed via EntityTypeSelector", async () => {
		await renderEntityList();
		await expect.element(page.getByText("Barack Obama")).toBeVisible();

		await page.getByRole("button", { name: "Type" }).click();
		await expect
			.element(page.getByText("Selected Entity Types"))
			.toBeVisible();
		await page.getByRole("button", { name: "Select..." }).click();

		const dialog = page.getByRole("dialog");
		await expect.element(dialog.getByText("Physical")).toBeVisible();

		// Uncheck Physical in the top-level section (0: Select All, 1: Abstract, 2: Physical)
		const checkboxes = dialog.getByRole("checkbox");
		await expect.element(checkboxes.nth(2)).toBeChecked();
		await checkboxes.nth(2).click();
		await expect.element(checkboxes.nth(2)).not.toBeChecked();

		await dialog
			.getByRole("button", { name: "Select", exact: true })
			.click();

		await vi.waitFor(() => {
			expect(
				JSON.parse(navState.url.searchParams.get("nodes") ?? "[]"),
			).toEqual(["ALL.Entity.Abstract.Social_And_Collective"]);
			expect(lastRequest().searchParams.getAll("nodes")).toEqual([
				"ALL.Entity.Abstract.Social_And_Collective",
			]);
		});
	});

	it("renders entity counts with empty selected types when ontology fetch fails", async () => {
		ontologyResponder = () => json({ detail: "boom", code: 500 }, 500);
		await renderEntityList();
		await expect.element(page.getByText("Barack Obama")).toBeVisible();

		await page.getByRole("button", { name: "Type" }).click();
		await expect
			.element(page.getByText("Selected Entity Types"))
			.toBeVisible();
		await expect
			.element(page.getByText("Physical"))
			.not.toBeInTheDocument();
	});
});
