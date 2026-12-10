import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { goto } from "$app/navigation";
import EntityList from "#lib/features/analytics/components/entity-list.svelte";
import {
	DEFAULT_ENTITY_TYPES,
	PAGE_SIZE,
} from "#lib/features/common/constants.ts";

// Story 099-entity-list-offset-pagination.
//   criterion 1: the list renders the shared `#lib/components/offset-pagination.svelte` page links instead of its own
//                Previous and Next buttons, with the `N total` entity count beside them in the footer.
//   criterion 2: the page is kept in the `offset` search param (sanitizeOffsetParam), not `cursor`;
//                GET /analytics/entity_counts is called with cursor = floor(offset / PAGE_SIZE) + 1, limit = PAGE_SIZE.
//   criterion 3: a page link sets offset = (page - 1) * PAGE_SIZE and keeps order_by and nodes; changing order_by or
//                the selected entity types removes `offset`.
//   criterion 4: an offset at or past the last entity is replaced (no new history entry) by the last real page's
//                offset once the server has answered; a missing, negative or non-numeric offset shows page 1.
//   criterion 5: when all entities fit on one page no page links are shown, but the total count is.
// Tests for story 099 name their criteria as "099 cN"; the rest cover existing behaviour.

// Wraps the shared OffsetPagination component so tests can see that the list renders it, and with what.
const offsetPaginationProps = vi.hoisted(
	() => [] as { total: number; offset: number; perPage: number }[],
);

vi.mock("#lib/components/offset-pagination.svelte", async (importOriginal) => {
	const original = (
		await importOriginal<
			typeof import("#lib/components/offset-pagination.svelte")
		>()
	).default;
	function OffsetPaginationSpy(
		...args: Parameters<typeof original>
	): ReturnType<typeof original> {
		offsetPaginationProps.push(args[1]);
		return original(...args);
	}
	return { default: OffsetPaginationSpy };
});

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

/** Answers every cursor with `total` entities; pages past the last real page are empty, like the backend. */
function pagedResponder(total: number) {
	return (url: URL): Response => {
		const cursor = Number(url.searchParams.get("cursor") ?? "1");
		const totalPages = Math.ceil(total / PAGE_SIZE);
		const items: EntityItem[] =
			cursor <= totalPages
				? [
						{
							entity: `entity-${cursor}`,
							entity_type: "Person",
							mention_count: cursor * 10,
							sentence_count: cursor * 5,
							document_count: cursor,
							mentions_per_document: 10,
						},
					]
				: [];
		return json(
			pageOf(items, {
				total,
				total_pages: totalPages,
				next_cursor: cursor < totalPages ? cursor + 1 : null,
				previous_cursor: cursor > 1 ? cursor - 1 : null,
			}),
		);
	};
}

/** Answers every cursor with one row named after it and `total` entities, whatever the cursor. */
function anyCursorResponder(total: number) {
	return (url: URL): Response => {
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
				{ total, total_pages: Math.ceil(total / PAGE_SIZE) },
			),
		);
	};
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

/** True when `goto` replaced the current history entry with a URL whose `offset` is `offset`. */
function replacedWithOffset(offset: string | null): boolean {
	return vi.mocked(goto).mock.calls.some(([href, options]) => {
		const url = new URL(String(href), "http://localhost/");
		const opts = options as { replace?: boolean } | undefined;
		return (
			url.searchParams.get("offset") === offset && opts?.replace === true
		);
	});
}

/** True when every `goto` call replaced the current history entry (no new history entry). */
function onlyReplaced(): boolean {
	return vi
		.mocked(goto)
		.mock.calls.every(
			([, options]) =>
				(options as { replace?: boolean } | undefined)?.replace ===
				true,
		);
}

// GET /analytics/entity_counts rejects a `cursor` above this (zEntityCountsQuery, backend PaginatedQuery).
// Kept as a literal so the test does not depend on the component's own constant.
const MAX_CURSOR = 1_000_000;

/** True when `goto` was ever given a URL carrying a `cursor` search param. */
function gotoEverSetCursor(): boolean {
	return vi
		.mocked(goto)
		.mock.calls.some(([href]) =>
			new URL(String(href), "http://localhost/").searchParams.has(
				"cursor",
			),
		);
}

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

// The old footer buttons were named exactly "Previous" and "Next"; OffsetPagination's own controls are
// labelled "Go to previous page" and "Go to next page", so exact matching tells them apart.
const oldPreviousButton = () =>
	page.getByRole("button", { name: "Previous", exact: true });
const oldNextButton = () =>
	page.getByRole("button", { name: "Next", exact: true });
const button = (name: string) =>
	page.getByRole("button", { name, exact: true });
const paginationNav = () => document.querySelector('[data-slot="pagination"]');

describe("EntityList", () => {
	beforeEach(() => {
		navState.setUrl("http://localhost/");
		vi.mocked(goto).mockClear();
		offsetPaginationProps.length = 0;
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

	it("falls back to the default order_by when the URL value is invalid", async () => {
		navState.setUrl("http://localhost/?order_by=bogus");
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

describe("EntityList shared offset pagination (099)", () => {
	beforeEach(() => {
		navState.setUrl("http://localhost/");
		vi.mocked(goto).mockClear();
		offsetPaginationProps.length = 0;
		responder = () => json(pageOf(DEFAULT_ITEMS));
		ontologyResponder = () => json(structuredClone(ONTOLOGY_PAYLOAD));
		stubFetch();
	});

	afterEach(() => {
		queryClient?.clear();
		vi.unstubAllGlobals();
	});

	describe("footer (c1)", () => {
		it("renders OffsetPagination with the entity total, offset and PAGE_SIZE", async () => {
			navState.setUrl(`http://localhost/?offset=${PAGE_SIZE}`);
			responder = pagedResponder(2 * PAGE_SIZE + 5);
			await renderEntityList();
			await expect.element(page.getByText("entity-2")).toBeVisible();

			await vi.waitFor(() =>
				expect(offsetPaginationProps.length).toBeGreaterThan(0),
			);
			const props =
				offsetPaginationProps[offsetPaginationProps.length - 1]!;
			expect(props.total).toBe(2 * PAGE_SIZE + 5);
			expect(props.offset).toBe(PAGE_SIZE);
			expect(props.perPage).toBe(PAGE_SIZE);
			await expect
				.element(button("Page 2"))
				.toHaveAttribute("aria-current", "page");
		});

		it("replaces the old Previous/Next buttons and page text with page links", async () => {
			responder = pagedResponder(2 * PAGE_SIZE + 5);
			await renderEntityList();
			await expect.element(page.getByText("entity-1")).toBeVisible();

			await expect.element(button("Page 1")).toBeVisible();
			await expect.element(button("Page 2")).toBeVisible();
			await expect.element(button("Page 3")).toBeVisible();
			expect(
				document.querySelectorAll('[data-slot="pagination"]'),
			).toHaveLength(1);
			await expect.element(oldPreviousButton()).not.toBeInTheDocument();
			await expect.element(oldNextButton()).not.toBeInTheDocument();
			expect(document.body.textContent).not.toMatch(/Page \d+ of \d+/);
		});

		it("shows the N total count beside the page links in the footer", async () => {
			const total = 2 * PAGE_SIZE + 5;
			responder = pagedResponder(total);
			await renderEntityList();
			await expect.element(page.getByText("entity-1")).toBeVisible();

			await expect
				.element(page.getByText(`${total} total`, { exact: true }))
				.toBeVisible();
			const pagination = paginationNav();
			expect(pagination).not.toBeNull();
			const count = Array.from(document.querySelectorAll("span")).find(
				(el) => el.textContent?.trim() === `${total} total`,
			);
			expect(count).toBeDefined();
			expect(count!.parentElement!.contains(pagination)).toBe(true);
			expect(count!.closest("table")).toBeNull();
		});
	});

	describe("offset search param and request cursor (c2, c4)", () => {
		it("requests cursor 1 and limit PAGE_SIZE without an offset", async () => {
			responder = anyCursorResponder(3 * PAGE_SIZE);
			await renderEntityList();
			await expect.element(page.getByText("entity-1")).toBeVisible();

			const url = lastRequest();
			expect(url.searchParams.get("cursor")).toBe("1");
			expect(url.searchParams.get("limit")).toBe(String(PAGE_SIZE));
		});

		it("requests cursor floor(offset / PAGE_SIZE) + 1 for ?offset=2*PAGE_SIZE (c2)", async () => {
			navState.setUrl(`http://localhost/?offset=${2 * PAGE_SIZE}`);
			responder = anyCursorResponder(3 * PAGE_SIZE);
			await renderEntityList();
			await expect.element(page.getByText("entity-3")).toBeVisible();

			for (const url of entityRequests) {
				expect(url.searchParams.get("cursor")).toBe("3");
				expect(url.searchParams.get("limit")).toBe(String(PAGE_SIZE));
			}
			expect(navState.url.searchParams.get("offset")).toBe(
				String(2 * PAGE_SIZE),
			);
		});

		it("rounds an offset that is not a multiple of PAGE_SIZE down to its page (c2)", async () => {
			navState.setUrl(`http://localhost/?offset=${PAGE_SIZE + 5}`);
			responder = anyCursorResponder(3 * PAGE_SIZE);
			await renderEntityList();
			await expect.element(page.getByText("entity-2")).toBeVisible();

			expect(lastRequest().searchParams.get("cursor")).toBe("2");
		});

		it("ignores a legacy cursor param and never writes cursor into the URL (c2)", async () => {
			navState.setUrl("http://localhost/?cursor=3");
			responder = pagedResponder(3 * PAGE_SIZE);
			await renderEntityList();
			await expect.element(page.getByText("entity-1")).toBeVisible();
			expect(lastRequest().searchParams.get("cursor")).toBe("1");

			// The stale cursor is dropped from the URL on mount, replacing the history entry.
			await vi.waitFor(() =>
				expect(navState.url.searchParams.has("cursor")).toBe(false),
			);
			expect(vi.mocked(goto)).toHaveBeenCalled();
			expect(onlyReplaced()).toBe(true);

			await button("Page 2").click();
			await expect.element(page.getByText("entity-2")).toBeVisible();
			expect(gotoEverSetCursor()).toBe(false);
		});

		it.each([
			["a negative", "-20"],
			["a non-numeric", "abc"],
			["an empty", ""],
		])("shows the first page for %s offset (c4)", async (_label, raw) => {
			navState.setUrl(
				`http://localhost/?offset=${encodeURIComponent(raw)}`,
			);
			responder = anyCursorResponder(3 * PAGE_SIZE);
			await renderEntityList();
			await expect.element(page.getByText("entity-1")).toBeVisible();

			for (const url of entityRequests) {
				expect(url.searchParams.get("cursor")).toBe("1");
			}
		});
	});

	describe("page links and resets (c3)", () => {
		it("a page link sets offset to (page - 1) * PAGE_SIZE and keeps order_by and nodes", async () => {
			const nodes = JSON.stringify(["ALL.Entity.Physical"]);
			navState.setUrl(
				`http://localhost/?order_by=document_count&nodes=${encodeURIComponent(nodes)}`,
			);
			responder = pagedResponder(2 * PAGE_SIZE + 5);
			await renderEntityList();
			await expect.element(page.getByText("entity-1")).toBeVisible();

			await button("Page 3").click();

			await expect.element(page.getByText("entity-3")).toBeVisible();
			const url = navState.url;
			expect(url.searchParams.get("offset")).toBe(String(2 * PAGE_SIZE));
			expect(url.searchParams.get("order_by")).toBe("document_count");
			expect(url.searchParams.get("nodes")).toBe(nodes);
			expect(url.searchParams.has("cursor")).toBe(false);
			const request = lastRequest();
			expect(request.searchParams.get("cursor")).toBe("3");
			expect(request.searchParams.get("order_by")).toBe("document_count");
			expect(request.searchParams.getAll("nodes")).toEqual([
				"ALL.Entity.Physical",
			]);
		});

		it("going back to page 1 requests cursor 1", async () => {
			navState.setUrl(`http://localhost/?offset=${PAGE_SIZE}`);
			responder = pagedResponder(2 * PAGE_SIZE + 5);
			await renderEntityList();
			await expect.element(page.getByText("entity-2")).toBeVisible();

			await button("Page 1").click();

			await expect.element(page.getByText("entity-1")).toBeVisible();
			expect(Number(navState.url.searchParams.get("offset") ?? "0")).toBe(
				0,
			);
			expect(lastRequest().searchParams.get("cursor")).toBe("1");
		});

		it("changing order_by removes offset and keeps nodes", async () => {
			const nodes = JSON.stringify(["ALL.Entity.Physical"]);
			navState.setUrl(
				`http://localhost/?offset=${PAGE_SIZE}&nodes=${encodeURIComponent(nodes)}`,
			);
			responder = pagedResponder(2 * PAGE_SIZE + 5);
			await renderEntityList();
			await expect.element(page.getByText("entity-2")).toBeVisible();

			await page.getByRole("button", { name: "Sentence Count" }).click();

			await vi.waitFor(() => {
				const request = lastRequest();
				expect(request.searchParams.get("order_by")).toBe(
					"sentence_count",
				);
				expect(request.searchParams.get("cursor")).toBe("1");
			});
			await expect.element(page.getByText("entity-1")).toBeVisible();
			expect(navState.url.searchParams.has("offset")).toBe(false);
			expect(navState.url.searchParams.has("cursor")).toBe(false);
			expect(navState.url.searchParams.get("order_by")).toBe(
				"sentence_count",
			);
			expect(navState.url.searchParams.get("nodes")).toBe(nodes);
		});

		it("changing the selected entity types removes offset and keeps order_by", async () => {
			navState.setUrl(
				`http://localhost/?offset=${PAGE_SIZE}&order_by=document_count`,
			);
			responder = pagedResponder(2 * PAGE_SIZE + 5);
			await renderEntityList();
			await expect.element(page.getByText("entity-2")).toBeVisible();
			await vi.waitFor(() => {
				expect(ontologyRequests.length).toBeGreaterThanOrEqual(1);
			});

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
				const request = lastRequest();
				expect(request.searchParams.getAll("nodes")).toEqual([
					"ALL.Entity.Abstract.Social_And_Collective",
				]);
				expect(request.searchParams.get("cursor")).toBe("1");
			});
			expect(navState.url.searchParams.has("offset")).toBe(false);
			expect(navState.url.searchParams.get("order_by")).toBe(
				"document_count",
			);
		});
	});

	describe("offset clamping (c4)", () => {
		it("replaces an offset past the last entity with the last page's offset, without a new history entry", async () => {
			const total = 2 * PAGE_SIZE + 5;
			navState.setUrl(
				`http://localhost/?offset=${5 * PAGE_SIZE}&order_by=document_count`,
			);
			responder = anyCursorResponder(total);
			await renderEntityList();

			await vi.waitFor(() =>
				expect(lastRequest().searchParams.get("cursor")).toBe("3"),
			);
			expect(entityRequests[0]!.searchParams.get("cursor")).toBe("6");
			await expect.element(page.getByText("entity-3")).toBeVisible();
			expect(navState.url.searchParams.get("offset")).toBe(
				String(2 * PAGE_SIZE),
			);
			expect(navState.url.searchParams.get("order_by")).toBe(
				"document_count",
			);
			expect(replacedWithOffset(String(2 * PAGE_SIZE))).toBe(true);
			expect(onlyReplaced()).toBe(true);
		});

		it("replaces an offset exactly at the entity total with the last page's offset", async () => {
			navState.setUrl(`http://localhost/?offset=${2 * PAGE_SIZE}`);
			responder = anyCursorResponder(2 * PAGE_SIZE);
			await renderEntityList();

			await vi.waitFor(() =>
				expect(navState.url.searchParams.get("offset")).toBe(
					String(PAGE_SIZE),
				),
			);
			expect(entityRequests[0]!.searchParams.get("cursor")).toBe("3");
			await expect.element(page.getByText("entity-2")).toBeVisible();
			expect(replacedWithOffset(String(PAGE_SIZE))).toBe(true);
			expect(onlyReplaced()).toBe(true);
		});

		it("clamps when the server answers an out-of-range page with no rows but the real total", async () => {
			// The backend returns `items: []` with the real `total` for a cursor past the last page.
			const total = 2 * PAGE_SIZE + 5;
			navState.setUrl(`http://localhost/?offset=${5 * PAGE_SIZE}`);
			responder = pagedResponder(total);
			await renderEntityList();

			await vi.waitFor(() =>
				expect(navState.url.searchParams.get("offset")).toBe(
					String(2 * PAGE_SIZE),
				),
			);
			await expect.element(page.getByText("entity-3")).toBeVisible();
			expect(entityRequests[0]!.searchParams.get("cursor")).toBe("6");
			expect(replacedWithOffset(String(2 * PAGE_SIZE))).toBe(true);
			expect(onlyReplaced()).toBe(true);
		});

		it("clamps an absurdly large offset with a valid capped request instead of an error", async () => {
			// Uncapped, floor(offset / PAGE_SIZE) + 1 would exceed the API's maximum cursor and the
			// generated client validator would reject the request before it is sent.
			const total = 2 * PAGE_SIZE + 5;
			navState.setUrl(
				`http://localhost/?offset=${MAX_CURSOR * PAGE_SIZE * 10}`,
			);
			responder = pagedResponder(total);
			await renderEntityList();

			// Wait until the list has settled on either the clamped last page or the error alert.
			await vi.waitFor(() =>
				expect(document.body.textContent).toMatch(
					/entity-3|Failed to load entities/,
				),
			);
			expect(document.body.textContent).not.toContain(
				"Failed to load entities",
			);
			await vi.waitFor(() =>
				expect(navState.url.searchParams.get("offset")).toBe(
					String(2 * PAGE_SIZE),
				),
			);
			await expect.element(page.getByText("entity-3")).toBeVisible();
			expect(document.body.textContent).not.toContain(
				"Failed to load entities",
			);
			expect(entityRequests[0]!.searchParams.get("cursor")).toBe(
				String(MAX_CURSOR),
			);
			for (const url of entityRequests) {
				expect(
					Number(url.searchParams.get("cursor")),
				).toBeLessThanOrEqual(MAX_CURSOR);
			}
			expect(replacedWithOffset(String(2 * PAGE_SIZE))).toBe(true);
			expect(onlyReplaced()).toBe(true);
		});

		it("keeps the last entity's offset, one below the total, on the last page", async () => {
			navState.setUrl(`http://localhost/?offset=${2 * PAGE_SIZE - 1}`);
			responder = pagedResponder(2 * PAGE_SIZE);
			await renderEntityList();

			await expect.element(page.getByText("entity-2")).toBeVisible();
			await new Promise((resolve) => setTimeout(resolve, 200));
			expect(entityRequests.length).toBeGreaterThan(0);
			for (const url of entityRequests) {
				expect(url.searchParams.get("cursor")).toBe("2");
			}
			expect(navState.url.searchParams.get("offset")).toBe(
				String(2 * PAGE_SIZE - 1),
			);
			expect(vi.mocked(goto)).not.toHaveBeenCalled();
		});

		it("keeps an offset that is within range", async () => {
			navState.setUrl(`http://localhost/?offset=${PAGE_SIZE}`);
			responder = anyCursorResponder(2 * PAGE_SIZE);
			await renderEntityList();

			await expect.element(page.getByText("entity-2")).toBeVisible();
			await new Promise((resolve) => setTimeout(resolve, 200));
			expect(
				entityRequests.map((url) => url.searchParams.get("cursor")),
			).not.toContain("1");
			expect(navState.url.searchParams.get("offset")).toBe(
				String(PAGE_SIZE),
			);
			expect(vi.mocked(goto)).not.toHaveBeenCalled();
		});
	});

	describe("single page (c5)", () => {
		it("shows no page links but still the total when all entities fit on one page", async () => {
			responder = () =>
				json(pageOf(DEFAULT_ITEMS, { total: 2, total_pages: 1 }));
			await renderEntityList();
			await expect.element(page.getByText("Barack Obama")).toBeVisible();

			await expect
				.element(page.getByText("2 total", { exact: true }))
				.toBeVisible();
			expect(paginationNav()).toBeNull();
			await expect.element(button("Page 1")).not.toBeInTheDocument();
			await expect.element(oldPreviousButton()).not.toBeInTheDocument();
			await expect.element(oldNextButton()).not.toBeInTheDocument();
		});

		it("shows no page links when the total is exactly PAGE_SIZE", async () => {
			responder = anyCursorResponder(PAGE_SIZE);
			await renderEntityList();
			await expect.element(page.getByText("entity-1")).toBeVisible();

			await expect
				.element(page.getByText(`${PAGE_SIZE} total`, { exact: true }))
				.toBeVisible();
			expect(paginationNav()).toBeNull();
		});

		it("shows page links and the total when there is one entity more than PAGE_SIZE", async () => {
			const total = PAGE_SIZE + 1;
			responder = pagedResponder(total);
			await renderEntityList();
			await expect.element(page.getByText("entity-1")).toBeVisible();

			await expect.element(button("Page 1")).toBeVisible();
			await expect.element(button("Page 2")).toBeVisible();
			await expect
				.element(page.getByText(`${total} total`, { exact: true }))
				.toBeVisible();
			expect(paginationNav()).not.toBeNull();
		});
	});
});
