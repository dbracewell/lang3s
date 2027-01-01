import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { goto } from "$app/navigation";
import { SearchPage, type SearchTab } from "#lib/features/search/index.ts";

const navState = vi.hoisted(() => {
	let currentUrl = new URL("http://localhost/search");
	const listeners = new Set<() => void>();
	return {
		get url() {
			return currentUrl;
		},
		listeners,
		setUrl(next: string) {
			currentUrl = new URL(next, "http://localhost/");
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
		},
	};
});

vi.mock("$app/navigation", () => ({
	goto: vi.fn(async (href: string | URL) => {
		navState.setUrl(String(href));
	}),
}));

type SearchRequest = {
	tab: SearchTab;
	q: string;
	mode: string;
	cursor: number;
	limit: number;
};
type Responder = (request: SearchRequest) => Response | Promise<Response>;

const TABS: SearchTab[] = ["documents", "sentences", "topics", "entities"];
const PATHS: Record<string, SearchTab> = {
	"/search/documents": "documents",
	"/search/sentences": "sentences",
	"/search/topics": "topics",
	"/search/kb-entities": "entities",
};
const TOTALS: Record<SearchTab, number> = {
	documents: 1234,
	sentences: 5678,
	topics: 91,
	entities: 82,
};
const SERVER_SECRET = "sqlalchemy.exc.OperationalError: secret dsn";
const UNAVAILABLE = "Search by meaning is temporarily unavailable";
const SYNTAX_ERROR = "A quote is not closed";
const HTML = "<img src=x onerror=alert(1)>";
const EMOJI = "👩‍💻";
const NO_RESULTS =
	/\bno (results|match|documents|sentences|topics|entities|kb)/i;

let requests: SearchRequest[] = [];
let documentCriteria: unknown[] = [];
let respond: Record<SearchTab, Responder>;
let queryClient: QueryClient;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

const failWith = (code: number, detail: string) => () =>
	json({ detail, code }, code);
const fail = failWith(500, SERVER_SECRET);

const results = (items: unknown[], total: number) =>
	json({ items, total, missing: [] });

const sentence = (id: string, text: string, ranges: [number, number][]) => ({
	id,
	text,
	ranges: ranges.map(([start, end]) => ({ start, end })),
});

const entity = (
	id: number,
	canonical_name: string,
	matched_name: string | null,
	document_count: number,
) => ({
	id,
	canonical_name,
	matched_name,
	document_count,
	ontology_path: "ALL.Entity.Abstract.Organization",
	ontology_name: "Organization",
	mention_count: 999,
});

// Not in alphabetical order, because results stay in the order of the API.
const ITEMS: Record<SearchTab, unknown[]> = {
	documents: [
		{
			id: "d2",
			title: `Zebra ${HTML}`,
			score: 0.1,
			matched: [0],
			sentences: [
				{
					...sentence("s1", `${EMOJI} uses solar ${HTML}`, [[9, 14]]),
					criteria: [0],
				},
				{ ...sentence("s2", "Second match", []), criteria: [0] },
				{
					...sentence("s3", "wind or wind", [
						[0, 4],
						[8, 12],
					]),
					criteria: [0],
				},
			],
		},
		{ id: "d1", title: "Alpha", score: 0.9, matched: [0], sentences: [] },
	],
	sentences: [
		{
			...sentence("s1", `${EMOJI} uses solar ${HTML}`, [[9, 14]]),
			document_id: "d2",
			document_title: `Zebra ${HTML}`,
			score: 0.1,
			matched_by: ["keyword"],
		},
		{
			...sentence("s2", "Sun on roofs", []),
			document_id: "d1",
			document_title: "Alpha",
			score: 0.9,
			matched_by: ["semantic"],
		},
	],
	topics: [
		{ name: `R&D #1 ${HTML}`, document_count: 37 },
		{ name: "Climate", document_count: 46 },
	],
	entities: [
		entity(12, `Zebra ${HTML}`, "ZBR Inc.", 37),
		entity(7, "Alpha", "Alpha", 46),
		entity(9, "Gamma", null, 55),
	],
};

const respondAll = (responder: Responder): Record<SearchTab, Responder> => ({
	documents: responder,
	sentences: responder,
	topics: responder,
	entities: responder,
});

const succeed: Responder = ({ tab }) => results(ITEMS[tab], TOTALS[tab]);

function renderAt(url: string) {
	navState.setUrl(url);
	// Retries stay on, as in the app, so that the page itself has to turn them off.
	queryClient = new QueryClient();
	return render(QueryClientProvider, {
		props: { client: queryClient, children: SearchPage as never },
	}).container;
}

const tab = (name: SearchTab) =>
	page.getByRole("tab", { name: new RegExp(name, "i") });
const button = (name: string | RegExp) => page.getByRole("button", { name });

async function expectTotal(name: SearchTab, total: string) {
	await expect
		.element(
			page.getByRole("tab", {
				name: new RegExp(`${name}.*${total}`, "i"),
			}),
		)
		.toBeVisible();
}

const requestsOf = (name: SearchTab) =>
	requests.filter((request) => request.tab === name);

/** The state in the URL, with defaults filled in. */
function urlState() {
	const params = navState.url.searchParams;
	return {
		path: navState.url.pathname,
		q: params.get("q"),
		tab: params.get("tab") ?? "documents",
		offset: params.get("offset") ?? "0",
		mode: params.get("mode"),
	};
}

/** The pages that the visible results open, without repeats. */
function openedPages(): string[] {
	const hrefs = page
		.getByRole("link")
		.elements()
		.map((link) => new URL((link as HTMLAnchorElement).href))
		.map((url) => `${url.pathname}${decodeURIComponent(url.search)}`);
	return [...new Set(hrefs)];
}

const highlights = () =>
	[...document.querySelectorAll("mark")]
		.filter((mark) => mark.checkVisibility())
		.map((mark) => mark.textContent);

const occurrences = (container: HTMLElement, text: string) =>
	(container.textContent ?? "").split(text).length - 1;

beforeEach(() => {
	vi.mocked(goto).mockClear();
	requests = [];
	documentCriteria = [];
	respond = respondAll(succeed);
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const sent = new Request(input, init);
			const url = new URL(sent.url);
			const name = PATHS[url.pathname.replace("/api/py", "")];
			if (!name) return fail();
			let params = Object.fromEntries(url.searchParams);
			if (name === "documents") {
				const { criteria, ...paging } = await sent.json();
				documentCriteria.push(criteria);
				params = { ...paging, ...criteria[0] };
			}
			const request: SearchRequest = {
				tab: name,
				q: params.q,
				mode: params.mode,
				cursor: Number(params.cursor),
				limit: Number(params.limit),
			};
			requests.push(request);
			return respond[name](request);
		}),
	);
});

afterEach(() => {
	queryClient?.clear();
	vi.unstubAllGlobals();
});

describe("SearchPage", () => {
	it.each([
		["without a query", "", /\S/],
		["with a blank query", "?q=+++&tab=topics", /\S/],
		[
			"with a query that is too long",
			`?q=${"x".repeat(501)}`,
			/500|too long/i,
		],
	])(
		"explains itself and requests nothing %s",
		async (_name, search, text) => {
			const container = renderAt(`/search${search}`);

			await expect.poll(() => container.textContent).toMatch(text);
			expect(queryClient.isFetching()).toBe(0);
			expect(requests).toEqual([]);
		},
	);

	it.each([
		["", "hybrid"],
		["&mode=keyword", "keyword"],
	])("sends the query to all searches: %j", async (search, mode) => {
		// As long as the API allows, in characters that JavaScript counts as two.
		const q = "😀".repeat(500);
		renderAt(`/search?q=${q}${search}`);

		for (const name of TABS) {
			await expectTotal(name, TOTALS[name].toLocaleString("en-US"));
		}
		expect(requests).toHaveLength(4);
		expect(requests).toEqual(
			expect.arrayContaining(
				TABS.map((name) => ({
					tab: name,
					q,
					mode,
					cursor: 1,
					limit: 20,
				})),
			),
		);
		expect(documentCriteria).toEqual([[{ type: "text", q, mode }]]);
		await expect
			.element(tab("documents"))
			.toHaveAttribute("aria-selected", "true");
	});

	it.each<[SearchTab, string[], string[], string[]]>([
		[
			"documents",
			["/documents/d2", "/documents/d1"],
			[`uses solar ${HTML}`, "Second match", "wind or wind"],
			["solar", "wind", "wind"],
		],
		[
			"sentences",
			["/documents/d2", "/documents/d1"],
			[`uses solar ${HTML}`, `Zebra ${HTML}`, "Sun on roofs", "Alpha"],
			["solar"],
		],
		[
			"topics",
			[
				`/documents?topic=R&D+#1+${HTML.replaceAll(" ", "+")}`,
				"/documents?topic=Climate",
			],
			[`R&D #1 ${HTML}`, "37", "Climate", "46"],
			[],
		],
		[
			"entities",
			["/kb/12", "/kb/7", "/kb/9"],
			[`Zebra ${HTML}`, "Organization", "ZBR Inc.", "37", "46", "55"],
			[],
		],
	])("shows the results of %s", async (name, pages, texts, marks) => {
		const container = renderAt(`/search?q=solar&tab=${name}`);

		await expect.poll(openedPages).toEqual(pages);
		for (const text of texts) {
			expect(container.textContent).toContain(text);
		}
		expect(highlights()).toEqual(marks);
		expect(container.querySelector("img")).toBeNull();
	});

	it("shows the matched name of an entity only if it is another name", async () => {
		const container = renderAt("/search?q=alpha&tab=entities");

		await expect.poll(openedPages).toHaveLength(3);
		expect(occurrences(container, "Alpha")).toBe(1);
		expect(container.textContent).not.toContain("null");
	});

	it("opens a tab on its first page and keeps the search", async () => {
		const start = "/search?q=R%26D&tab=sentences&offset=40&mode=keyword";
		renderAt(start);
		await expectTotal("topics", "91");
		await tab("topics").click();

		await expect.poll(urlState).toEqual({
			path: "/search",
			q: "R&D",
			tab: "topics",
			offset: "0",
			mode: "keyword",
		});
		await expect
			.element(tab("topics"))
			.toHaveAttribute("aria-selected", "true");
		await expect.element(page.getByText("Climate")).toBeVisible();
		expect(vi.mocked(goto).mock.lastCall?.[1]?.replace ?? false).toBe(
			false,
		);

		// Back
		navState.setUrl(start);
		await expect
			.element(tab("sentences"))
			.toHaveAttribute("aria-selected", "true");
		await expect.element(page.getByText("Sun on roofs")).toBeVisible();
	});

	it("moves between the tabs with the arrow keys and opens one with Enter", async () => {
		renderAt("/search?q=solar");
		await expectTotal("sentences", "5,678");
		(tab("documents").element() as HTMLElement).focus();

		await userEvent.keyboard("{ArrowRight}");
		await expect.element(tab("sentences")).toHaveFocus();
		await userEvent.keyboard("{ArrowRight}");
		await expect.element(tab("topics")).toHaveFocus();
		await expect
			.element(tab("documents"))
			.toHaveAttribute("aria-selected", "true");
		expect(goto).not.toHaveBeenCalled();

		await userEvent.keyboard("{Enter}");
		await expect
			.element(tab("topics"))
			.toHaveAttribute("aria-selected", "true");
		expect(urlState()).toMatchObject({ q: "solar", tab: "topics" });
	});

	it("pages through the open tab only", async () => {
		respond.topics = ({ cursor }) =>
			results(
				[{ name: `Topic of page ${cursor}`, document_count: 1 }],
				91,
			);
		const cursors = (name: SearchTab) =>
			requestsOf(name).map(({ cursor }) => cursor);
		renderAt("/search?q=solar&tab=topics&offset=40&mode=keyword");

		await expect.element(page.getByText("Topic of page 3")).toBeVisible();
		await button("Go to next page").click();
		await expect.element(page.getByText("Topic of page 4")).toBeVisible();
		expect(urlState()).toEqual({
			path: "/search",
			q: "solar",
			tab: "topics",
			offset: "60",
			mode: "keyword",
		});
		expect(cursors("topics")).toEqual([3, 4]);
		for (const name of TABS.filter((other) => other !== "topics")) {
			expect(cursors(name)).toEqual([1]);
		}
	});

	it("goes to the last page if the URL is past it", async () => {
		respond.topics = ({ cursor }) =>
			results(
				cursor > 2
					? []
					: [{ name: `Page ${cursor}`, document_count: 1 }],
				25,
			);
		renderAt("/search?q=solar&tab=topics&offset=60");

		await expect.element(page.getByText("Page 2")).toBeVisible();
		expect(urlState()).toMatchObject({ tab: "topics", offset: "20" });
	});

	it("shows a syntax error once and no results, until the query is corrected", async () => {
		const container = renderAt("/search?q=solar");
		await expect.poll(openedPages).toHaveLength(2);

		respond = respondAll(failWith(422, SYNTAX_ERROR));
		respond.documents = failWith(422, `criteria[0]: ${SYNTAX_ERROR}`);
		navState.setUrl("/search?q=%22solar");
		await expect.poll(() => requests).toHaveLength(8);
		await expect.element(page.getByText(SYNTAX_ERROR)).toBeVisible();
		await expect.poll(() => queryClient.isFetching()).toBe(0);
		expect(occurrences(container, SYNTAX_ERROR)).toBe(1);
		expect(container.textContent).not.toContain("criteria[");
		expect(container.textContent).not.toMatch(NO_RESULTS);
		expect(openedPages()).toEqual([]);
		expect(button("Retry").elements()).toEqual([]);
		expect(requests).toHaveLength(8);

		respond = respondAll(succeed);
		navState.setUrl("/search?q=wind");
		await expect.poll(openedPages).toHaveLength(2);
		expect(container.textContent).not.toContain(SYNTAX_ERROR);
	});

	it("explains a syntax error when only the document search has answered", async () => {
		respond = respondAll(() => new Promise<Response>(() => {}));
		respond.documents = failWith(422, `criteria[0]: ${SYNTAX_ERROR}`);
		const container = renderAt("/search?q=%22solar");

		await expect.element(page.getByText(SYNTAX_ERROR)).toBeVisible();
		expect(queryClient.isFetching()).toBe(3);
		expect(container.textContent).not.toContain("criteria[");
	});

	it.each(TABS)(
		"shows that %s are loading, then have no results",
		async (name) => {
			const response = Promise.withResolvers<Response>();
			respond[name] = () => response.promise;
			const container = renderAt(`/search?q=solar&tab=${name}`);

			await expect.element(page.getByRole("status")).toBeVisible();
			for (const other of TABS.filter((other) => other !== name)) {
				await expectTotal(other, TOTALS[other].toLocaleString("en-US"));
			}
			expect(tab(name).element().textContent).not.toMatch(/\d/);
			expect(container.textContent).not.toMatch(NO_RESULTS);

			response.resolve(results([], 0));
			await expect.poll(() => container.textContent).toMatch(NO_RESULTS);
			await expectTotal(name, "0");
			expect(openedPages()).toEqual([]);
		},
	);

	it.each(TABS)("keeps a failure of %s to its tab", async (name) => {
		respond[name] = fail;
		const container = renderAt(`/search?q=solar&tab=${name}`);

		await expect.element(button("Retry")).toBeVisible();
		for (const other of TABS.filter((other) => other !== name)) {
			await expectTotal(other, TOTALS[other].toLocaleString("en-US"));
		}
		expect(container.textContent).not.toContain(SERVER_SECRET);
		expect(container.textContent).not.toMatch(NO_RESULTS);
		// No automatic retry has run or is waiting.
		expect(queryClient.isFetching()).toBe(0);
		expect(requests).toHaveLength(4);

		respond[name] = succeed;
		await button("Retry").click();
		await expectTotal(name, TOTALS[name].toLocaleString("en-US"));
		await expect.poll(() => openedPages().length).toBeGreaterThan(1);
		expect(button("Retry").elements()).toEqual([]);
		expect(requestsOf(name)).toHaveLength(2);
		expect(requests).toHaveLength(5);
	});

	it("offers to search by words only when search by meaning is unavailable", async () => {
		const unavailable = failWith(503, UNAVAILABLE);
		respond = respondAll((request) =>
			request.mode === "keyword" ? succeed(request) : unavailable(),
		);
		renderAt("/search?q=R%26D&tab=topics");

		await expect.element(page.getByText(UNAVAILABLE)).toBeVisible();
		expect(queryClient.isFetching()).toBe(0);
		expect(requests).toHaveLength(4);
		await button("Search by words only").click();

		await expect.element(page.getByText("Climate")).toBeVisible();
		const state = { path: "/search", q: "R&D", tab: "topics", offset: "0" };
		expect(urlState()).toEqual({ ...state, mode: "keyword" });
		expect(requests.slice(4).map(({ mode }) => mode)).toEqual(
			Array(4).fill("keyword"),
		);
		expect(page.getByText(UNAVAILABLE).elements()).toEqual([]);

		respond = respondAll(succeed);
		await button(/by meaning/i).click();
		await expect.poll(urlState).toEqual({ ...state, mode: null });
		await expect.element(page.getByText("Climate")).toBeVisible();
		expect(button(/by meaning/i).elements()).toEqual([]);
	});

	it("does not offer words only again when that search is unavailable", async () => {
		const detail = "The search took too long";
		respond.topics = failWith(503, detail);
		renderAt("/search?q=solar&tab=topics&mode=keyword");

		await expect.element(page.getByText(detail)).toBeVisible();
		await expect.element(button(/by meaning/i)).toBeVisible();
		expect(button("Search by words only").elements()).toEqual([]);
	});
});
