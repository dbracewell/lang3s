import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { tick } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type Locator, page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import { goto } from "$app/navigation";
import type { Document } from "#lib/clients/core/types.gen.ts";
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
let documentRequests: string[] = [];
let respondDocument: (id: string) => Response;
let respondKbEntity: (id: number) => Response;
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

/** The document of the examples, with two sentences. */
const EXAMPLE: Document = {
	id: "d9",
	title: `Offshore ${HTML}`,
	text: {
		id: "t9",
		document_id: "d9",
		start: 0,
		end: 2,
		content: `Rotors ${HTML} Blades`,
		annotations: [`Rotors ${HTML}`, "Blades"].map((content, index) => ({
			id: `s${index + 8}`,
			document_id: "d9",
			sentence_index: index,
			source: "test",
			content,
			start: index,
			end: index + 1,
			type_: "sentence",
			value: "sentence",
		})),
	},
};

const respondAll = (responder: Responder): Record<SearchTab, Responder> => ({
	documents: responder,
	sentences: responder,
	topics: responder,
	entities: responder,
});

const kbEntity = (id: number) =>
	json(ITEMS.entities.find((item) => (item as { id: number }).id === id));

const exampleDocument = (id: string) =>
	id === EXAMPLE.id ? json(EXAMPLE) : failWith(404, "Document not found")();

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

const escapeRegExp = (text: string) =>
	text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const addButton = (name: string) =>
	button(new RegExp(`^add\\b.*${escapeRegExp(name)}`, "i"));
const removeButton = (name: string) =>
	button(new RegExp(`^remove\\b.*${escapeRegExp(name)}`, "i"));
/** The criterion in the list above the tabs. */
const criterion = (name: string) =>
	page.getByRole("listitem").filter({ has: removeButton(name) });
/** Turns on and off whether the criterion is required. */
function requiredToggle(name: string) {
	const text = escapeRegExp(name);
	const options = {
		name: new RegExp(`requir.*${text}|${text}.*requir`, "i"),
	};
	return page
		.getByRole("checkbox", options)
		.or(page.getByRole("switch", options))
		.or(page.getByRole("button", options));
}
const isOn = (toggle: Element) =>
	toggle.matches(":checked, [aria-checked=true], [aria-pressed=true]");
const panel = () => page.getByRole("tabpanel");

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

/** The criteria in the URL, and whether the text of the search box is required. */
const urlCriteria = () => ({
	q_required: navState.url.searchParams.get("q_required"),
	c: navState.url.searchParams.getAll("c"),
});

/** The parameters of `count` topics. */
const topicParams = (count: number) =>
	Array.from({ length: count }, (_, index) => `&c=topic:T${index}.`).join("");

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
	respondKbEntity = kbEntity;
	documentRequests = [];
	respondDocument = exampleDocument;
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const sent = new Request(input, init);
			const url = new URL(sent.url);
			const path = url.pathname.replace("/api/py", "");
			const kbId = /^\/kb\/entities\/(\d+)$/.exec(path)?.[1];
			if (kbId) return respondKbEntity(Number(kbId));
			const documentId = /^\/doc\/([^/]+)$/.exec(path)?.[1];
			if (documentId) {
				const id = decodeURIComponent(documentId);
				documentRequests.push(id);
				return respondDocument(id);
			}
			const name = PATHS[path];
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
		expect(documentCriteria).toEqual([
			[{ type: "text", q, mode, required: false }],
		]);
		await expect
			.element(tab("documents"))
			.toHaveAttribute("aria-selected", "true");
	});

	it.each<[SearchTab, string[], string[], string[]]>([
		[
			"documents",
			[
				"/documents/d2",
				"/documents/d2?sentence=s1",
				"/documents/d2?sentence=s2",
				"/documents/d2?sentence=s3",
				"/documents/d1",
			],
			[`uses solar ${HTML}`, "Second match", "wind or wind"],
			["solar", "wind", "wind"],
		],
		[
			"sentences",
			[
				"/documents/d2?sentence=s1",
				"/documents/d2",
				"/documents/d1?sentence=s2",
				"/documents/d1",
			],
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

	it.each<SearchTab>(["documents", "sentences"])(
		"opens a document at the sentence or at the top from the %s",
		async (name) => {
			const found = sentence("s&1 #+é/%26", "Wind and solar", [[9, 14]]);
			respond.documents = () =>
				results(
					[
						{
							id: "d1",
							title: "Alpha",
							score: 0.5,
							matched: [0],
							sentences: [{ ...found, criteria: [0] }],
						},
					],
					1,
				);
			respond.sentences = () =>
				results(
					[
						{
							...found,
							document_id: "d1",
							document_title: "Alpha",
							score: 0.5,
							matched_by: ["keyword"],
						},
					],
					1,
				);
			renderAt(`/search?q=solar&tab=${name}`);

			for (const [text, params] of [
				["Wind and solar", [["sentence", found.id]]],
				["Alpha", []],
			] as const) {
				const link = page.getByRole("link", { name: text });
				await expect.element(link).toBeVisible();
				const url = new URL((link.element() as HTMLAnchorElement).href);
				expect(url.pathname).toBe("/documents/d1");
				expect([...url.searchParams]).toEqual(params);
			}
		},
	);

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
		await expect.poll(openedPages).toContain("/documents/d1");

		respond = respondAll(failWith(422, SYNTAX_ERROR));
		respond.documents = failWith(422, `criteria[0]: ${SYNTAX_ERROR}`);
		navState.setUrl("/search?q=%22solar");
		await expect.poll(() => requests).toHaveLength(8);
		await expect.element(page.getByText(SYNTAX_ERROR)).toBeVisible();
		await expect.poll(() => queryClient.isFetching()).toBe(0);
		expect(occurrences(container, SYNTAX_ERROR)).toBe(1);
		await expect
			.element(criterion(`"solar`))
			.toHaveTextContent(SYNTAX_ERROR);
		expect(container.textContent).not.toContain("criteria[");
		expect(container.textContent).not.toMatch(NO_RESULTS);
		expect(openedPages()).toEqual([]);
		expect(button("Retry").elements()).toEqual([]);
		expect(requests).toHaveLength(8);

		respond = respondAll(succeed);
		navState.setUrl("/search?q=wind");
		await expect.poll(openedPages).toContain("/documents/d1");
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

	it("still offers to search by meaning after all criteria are removed", async () => {
		renderAt("/search?mode=keyword&c=topic:Climate");
		await button(/remove all/i).click();

		await expect.poll(() => navState.url.search).toBe("?mode=keyword");
		await expect.element(removeButton("Climate")).not.toBeInTheDocument();
		await expect.element(button(/by meaning/i)).toBeVisible();
		await button(/by meaning/i).click();
		await expect.poll(() => navState.url.search).toBe("");
		await expect.element(button(/by meaning/i)).not.toBeInTheDocument();
	});

	it("does not offer words only again when that search is unavailable", async () => {
		const detail = "The search took too long";
		respond.topics = failWith(503, detail);
		renderAt("/search?q=solar&tab=topics&mode=keyword");

		await expect.element(page.getByText(detail)).toBeVisible();
		await expect.element(button(/by meaning/i)).toBeVisible();
		expect(button("Search by words only").elements()).toEqual([]);
	});

	it("searches the documents with all criteria and the other tabs with the text", async () => {
		const topic = ITEMS.topics[0] as { name: string };
		const params = new URLSearchParams([
			["q", "solar"],
			["q_required", "true"],
			["mode", "keyword"],
			["c", `topic:${topic.name}`],
			["c", "entity!:12"],
			["c", "text:wind"],
			["c", "document:d9"],
			["c", "sentence!:s8/d9"],
			["c", "sentence:s9/d9"],
		]);
		const container = renderAt(`/search?${params}`);

		for (const name of TABS) {
			await expectTotal(name, TOTALS[name].toLocaleString("en-US"));
		}
		expect(documentCriteria).toEqual([
			[
				{ type: "text", q: "solar", mode: "keyword", required: true },
				{ type: "topic", name: topic.name, required: false },
				{ type: "kb_entity", kb_entity_id: 12, required: true },
				{ type: "text", q: "wind", mode: "keyword", required: false },
				{
					type: "similar_document",
					document_id: "d9",
					required: false,
				},
				{ type: "similar_sentence", sentence_id: "s8", required: true },
				{
					type: "similar_sentence",
					sentence_id: "s9",
					required: false,
				},
			],
		]);

		for (const [name, kind, required] of [
			["solar", /text/i, true],
			[topic.name, /topic/i, false],
			[`Zebra ${HTML}`, /entity/i, true],
			["wind", /text/i, false],
			[`Offshore ${HTML}`, /similar.*document|document.*similar/i, false],
			[`Rotors ${HTML}`, /similar.*sentence|sentence.*similar/i, true],
			["Blades", /similar.*sentence|sentence.*similar/i, false],
		] as const) {
			await expect.element(criterion(name)).toHaveTextContent(kind);
			await expect.element(criterion(name)).toHaveTextContent(name);
			expect(isOn(requiredToggle(name).element())).toBe(required);
		}
		expect(container.querySelector("img")).toBeNull();
		// Three examples from one document.
		expect(documentRequests).toEqual(["d9"]);
		// Explains what required means.
		expect(container.textContent).toMatch(/must match/i);
		expect(container.textContent).toMatch(/order|rank/i);

		const onlyText = /only.*(text|search box)/i;
		await expect.element(panel()).not.toHaveTextContent(onlyText);
		for (const name of TABS.slice(1)) {
			await tab(name).click();
			await expect.element(panel()).toHaveTextContent(onlyText);
			expect(requestsOf(name)).toMatchObject([
				{ q: "solar", mode: "keyword" },
			]);
		}
		expect(urlCriteria()).toEqual({
			q_required: "true",
			c: params.getAll("c"),
		});
	});

	it("searches only documents without text, and the other tabs ask for it", async () => {
		const container = renderAt("/search?c=topic:Climate");

		await expectTotal("documents", "1,234");
		expect(documentCriteria).toEqual([
			[{ type: "topic", name: "Climate", required: false }],
		]);
		for (const name of TABS.slice(1)) {
			await tab(name).click();
			await expect
				.element(panel())
				.toHaveTextContent(/\btext\b|search box/i);
			expect(container.textContent).not.toMatch(NO_RESULTS);
			expect(page.getByRole("status").elements()).toEqual([]);
		}
		expect(requests.map((request) => request.tab)).toEqual(["documents"]);
	});

	it.each<[SearchTab, string, string]>([
		["topics", `R&D #1 ${HTML}`, `topic:R&D #1 ${HTML}`],
		["entities", "Alpha", "entity:7"],
	])(
		"adds a result of %s with the keyboard, once",
		async (name, result, added) => {
			renderAt(`/search?q=solar&tab=${name}&offset=20&c=topic!:Old`);

			await expect.element(addButton(result)).toBeVisible();
			(addButton(result).element() as HTMLElement).focus();
			await userEvent.keyboard("{Enter}");

			const expected = { q_required: null, c: ["topic!:Old", added] };
			await expect.poll(urlCriteria).toEqual(expected);
			expect(urlState()).toMatchObject({
				q: "solar",
				tab: name,
				offset: "0",
			});
			await expect.element(criterion(result)).toBeVisible();
			await expect.poll(() => documentCriteria).toHaveLength(2);
			expect(documentCriteria[1]).toHaveLength(3);

			// Whether the button is still there or not, a second click adds nothing.
			await expect.poll(() => queryClient.isFetching()).toBe(0);
			for (const again of addButton(result).elements()) {
				(again as HTMLElement).click();
			}
			await tick();
			expect(urlCriteria()).toEqual(expected);
		},
	);

	it("adds nothing at 20 criteria, and says so", async () => {
		const limit = /reached|limit|maximum|at most/i;
		const container = renderAt(
			`/search?q=solar&tab=topics${topicParams(19)}`,
		);
		await expect
			.element(page.getByRole("link", { name: "Climate" }))
			.toBeVisible();
		await expect.element(removeButton("T18.")).toBeVisible();
		expect(container.textContent).toMatch(limit);
		expect(container.textContent).toMatch(/\b20\b/);

		for (const add of addButton("Climate").elements()) {
			(add as HTMLElement).click();
		}
		await tick();
		expect(urlCriteria().c).toHaveLength(19);

		await removeButton("T0.").click();
		await expect.poll(() => container.textContent).not.toMatch(limit);
		await addButton("Climate").click();
		await expect.poll(() => urlCriteria().c.at(-1)).toBe("topic:Climate");
	});

	it("does not search documents with 21 criteria until one is removed", async () => {
		renderAt(`/search?q=solar${topicParams(20)}`);

		await expectTotal("entities", "82");
		await expect
			.element(panel())
			.toHaveTextContent(/remove (one|a|at least)\b|too many/i);
		expect(documentCriteria).toEqual([]);
		expect(requests).toHaveLength(3);

		await removeButton("T19.").click();
		await expectTotal("documents", "1,234");
		expect(documentCriteria).toHaveLength(1);
		expect(documentCriteria[0]).toHaveLength(20);
	});

	it.each<
		[string, () => Locator, string | null, ReturnType<typeof urlCriteria>]
	>([
		[
			"removes the text",
			() => removeButton("solar"),
			null,
			{ q_required: null, c: ["topic:Climate", "entity!:7"] },
		],
		[
			"removes a topic",
			() => removeButton("Climate"),
			"solar",
			{ q_required: "true", c: ["entity!:7"] },
		],
		[
			"removes all",
			() => button(/remove all/i),
			null,
			{ q_required: null, c: [] },
		],
		[
			"makes the text optional",
			() => requiredToggle("solar"),
			"solar",
			{ q_required: null, c: ["topic:Climate", "entity!:7"] },
		],
		[
			"makes a topic required",
			() => requiredToggle("Climate"),
			"solar",
			{ q_required: "true", c: ["topic!:Climate", "entity!:7"] },
		],
		[
			"makes a KB entity optional",
			() => requiredToggle("Alpha"),
			"solar",
			{ q_required: "true", c: ["topic:Climate", "entity:7"] },
		],
	])(
		"%s with the keyboard, keeps the focus near, and the back button undoes it",
		async (_name, control, q, expected) => {
			const start =
				"/search?q=solar&q_required=true&tab=sentences&offset=20&c=topic:Climate&c=entity!:7";
			renderAt(start);
			await expect.element(criterion("Alpha")).toBeVisible();

			await expect.element(control()).toBeVisible();
			(control().element() as HTMLElement).focus();
			await userEvent.keyboard(" ");

			await expect.poll(urlCriteria).toEqual(expected);
			// After the page has changed, in the list or in the field that adds criteria.
			await tick();
			await expect
				.poll(() =>
					document.activeElement?.matches(
						"li :enabled, [role=combobox]:enabled",
					),
				)
				.toBe(true);
			expect(urlState()).toMatchObject({
				path: "/search",
				q,
				tab: "sentences",
				offset: "0",
			});
			expect(vi.mocked(goto).mock.lastCall?.[1]?.replace ?? false).toBe(
				false,
			);

			navState.setUrl(start);
			for (const [name, required] of [
				["solar", true],
				["Climate", false],
				["Alpha", true],
			] as const) {
				await expect.element(requiredToggle(name)).toBeVisible();
				await expect
					.poll(() => isOn(requiredToggle(name).element()))
					.toBe(required);
			}
		},
	);

	it.each([
		["document", "d9", /similar.*Offshore|Offshore.*similar/i],
		["sentence", "s9/d9", /similar.*Blades|Blades.*similar/i],
	])(
		"requires and removes an example %s, and the back button undoes it",
		async (kind, id, name) => {
			const start = `/search?c=${kind}:${id}&c=topic:Climate`;
			const required = page.getByRole("checkbox", { name });
			const remove = page.getByRole("button", { name });
			renderAt(start);

			await required.click();
			await expect
				.poll(() => urlCriteria().c)
				.toEqual([`${kind}!:${id}`, "topic:Climate"]);
			await expect.element(required).toBeChecked();
			await remove.click();
			await expect.poll(() => urlCriteria().c).toEqual(["topic:Climate"]);
			await expect.element(remove).not.toBeInTheDocument();

			navState.setUrl(start);
			await expect.element(remove).toBeVisible();
			await expect.element(required).not.toBeChecked();
		},
	);

	it("keeps the criteria on the next page of a tab", async () => {
		renderAt(
			"/search?q=solar&q_required=true&c=topic!:Climate&c=text:wind",
		);
		await expectTotal("sentences", "5,678");
		await tab("sentences").click();
		await button("Go to next page").click();

		await expect.poll(() => urlState().offset).toBe("20");
		expect(urlCriteria()).toEqual({
			q_required: "true",
			c: ["topic!:Climate", "text:wind"],
		});
	});

	it("shows which criteria a document matched, if there is more than one", async () => {
		respond.documents = () =>
			results(
				[
					{
						id: "d1",
						title: "Report",
						score: 0.5,
						matched: [0, 2, 3],
						sentences: [],
					},
					{
						id: "d2",
						title: "Letter",
						score: 0.5,
						matched: [1, 4],
						sentences: [],
					},
				],
				2,
			);
		const result = (title: string) =>
			page
				.getByRole("listitem")
				.filter({ has: page.getByRole("link", { name: title }) });
		renderAt(
			"/search?q=solar&c=topic:Climate&c=entity:7&c=document:d9&c=sentence:s9/d9",
		);

		await expect.element(result("Report")).toHaveTextContent("solar");
		await expect.element(result("Report")).toHaveTextContent("Alpha");
		await expect
			.element(result("Report"))
			.toHaveTextContent(/similar.*Offshore/i);
		await expect.element(result("Report")).not.toHaveTextContent("Climate");
		await expect.element(result("Report")).not.toHaveTextContent("Blades");
		await expect.element(result("Letter")).toHaveTextContent("Climate");
		await expect
			.element(result("Letter"))
			.toHaveTextContent(/similar.*Blades/i);
		await expect.element(result("Letter")).not.toHaveTextContent("solar");

		navState.setUrl("/search?q=solar");
		await expect.element(criterion("Climate")).not.toBeInTheDocument();
		await expect.element(result("Report")).toBeVisible();
		await expect.element(result("Report")).not.toHaveTextContent("solar");
	});

	it.each([
		["topic!:Gone", "Gone", true],
		["topic:Gone", "Gone", false],
		["entity!:404", "404", true],
		["entity:404", "404", false],
		["document!:gone", "gone", true],
		["document:gone", "gone", false],
		["sentence!:gone/d9", "gone", true],
		["sentence:gone/lost", "gone", false],
	])(
		"marks a criterion that does not exist: %s",
		async (missing, name, required) => {
			respondKbEntity = (id) =>
				id === 404
					? failWith(404, "KB entity not found")()
					: kbEntity(id);
			respond.documents = () =>
				json({
					items: required ? [] : ITEMS.documents,
					total: required ? 0 : 2,
					missing: [1],
				});
			renderAt(`/search?q=solar&c=${missing}&c=topic:Climate`);

			await expect
				.element(criterion(name))
				.toHaveTextContent(/not found/i);
			await expect
				.element(criterion("Climate"))
				.not.toHaveTextContent(/not found/i);
			await expectTotal("documents", required ? "0" : "2");
			const reason =
				/required.*(not found|exist)|(not found|exist).*required/i;
			if (required) {
				await expect.element(panel()).toHaveTextContent(reason);
			} else {
				await expect.element(panel()).not.toHaveTextContent(reason);
			}
		},
	);

	it.each<[string, string, string, (id: string) => Response]>([
		["a KB entity", "entity:12", "12", fail],
		["a document", "document:d9", "d9", fail],
		["a sentence", "sentence:s9/d9", "s9", fail],
		[
			"a sentence that its document no longer has",
			"sentence:s404/d9",
			"s404",
			exampleDocument,
		],
	])(
		"shows the id of %s whose name cannot be loaded, and still searches",
		async (_name, param, id, respondExample) => {
			respondKbEntity = fail;
			respondDocument = respondExample;
			const container = renderAt(`/search?c=${param}`);

			await expectTotal("documents", "1,234");
			await expect.element(criterion(id)).toBeVisible();
			await expect
				.element(criterion(id))
				.not.toHaveTextContent(/not found/i);
			expect(container.textContent).not.toContain(SERVER_SECRET);
		},
	);

	it.each([
		["q=solar&", 2],
		["", 1],
	])(
		"shows a syntax error at the added text that caused it: %j",
		async (q, position) => {
			respond.documents = failWith(
				422,
				`criteria[${position}]: ${SYNTAX_ERROR}`,
			);
			const container = renderAt(
				`/search?${q}c=topic:Climate&c=text:%22wind&c=text:sun`,
			);

			await expect
				.element(criterion(`"wind`))
				.toHaveTextContent(SYNTAX_ERROR);
			expect(occurrences(container, SYNTAX_ERROR)).toBe(1);
			expect(container.textContent).not.toContain("criteria[");
			expect(container.textContent).not.toMatch(NO_RESULTS);
			expect(button("Retry").elements()).toEqual([]);
		},
	);

	it("keeps a syntax error of an added text to the documents", async () => {
		respond.documents = failWith(422, `criteria[1]: ${SYNTAX_ERROR}`);
		renderAt("/search?q=solar&tab=topics&c=text:%22wind");

		await expect
			.element(criterion(`"wind`))
			.toHaveTextContent(SYNTAX_ERROR);
		for (const name of TABS.slice(1)) {
			await expectTotal(name, TOTALS[name].toLocaleString("en-US"));
		}
		await expect
			.element(page.getByRole("link", { name: "Climate" }))
			.toBeVisible();
	});

	it("shows a rejection that names no criterion with the documents", async () => {
		respond.documents = failWith(422, SYNTAX_ERROR);
		const container = renderAt("/search?q=solar&c=text:wind");

		await expect.element(panel()).toHaveTextContent(SYNTAX_ERROR);
		expect(occurrences(container, SYNTAX_ERROR)).toBe(1);
	});

	describe("with KB entities of the same name", () => {
		const england = (id: number, ontology_name: string) => ({
			...entity(id, "England", null, 1),
			ontology_name,
		});

		it.each(["Person", "Organization"])(
			"shows a document that matched both, with the types Organization and %s",
			async (type) => {
				respondKbEntity = (id) =>
					json(england(id, id === 1 ? "Organization" : type));
				respond.documents = () =>
					results(
						[
							{
								id: "d1",
								title: "Report",
								score: 0.5,
								matched: [0, 1],
								sentences: [],
							},
						],
						1,
					);
				renderAt("/search?c=entity:1&c=entity:2&c=text:x");

				const link = page.getByRole("link", { name: "Report" });
				const result = page.getByRole("listitem").filter({ has: link });
				await expect.element(link).toBeVisible();
				await expect
					.element(result)
					.toHaveTextContent(/England.*England/);
				await expect.element(result).toHaveTextContent("Organization");
				await expect.element(result).toHaveTextContent(type);
			},
		);

		it("tells them apart by their type in the buttons that add them", async () => {
			respond.entities = () =>
				results([england(1, "Organization"), england(2, "Person")], 2);
			renderAt("/search?q=england&tab=entities");
			const add = (type: string) =>
				button(new RegExp(`^add\\b(?=.*England)(?=.*${type})`, "i"));

			await expect.element(add("Organization")).toBeVisible();
			await add("Person").click();
			await expect.poll(() => urlCriteria().c).toEqual(["entity:2"]);
		});

		it("tells them apart by their type in the list and its controls", async () => {
			respondKbEntity = (id) =>
				json(england(id, id === 1 ? "Organization" : "Person"));
			renderAt("/search?c=entity:1&c=entity:2&c=text:x");
			const both = (type: string) => `(?=.*England)(?=.*${type})`;
			const remove = (type: string) =>
				button(new RegExp(`^remove\\b${both(type)}`, "i"));

			for (const type of ["Organization", "Person"]) {
				await expect
					.element(
						page
							.getByRole("listitem")
							.filter({ has: remove(type) }),
					)
					.toHaveTextContent(new RegExp(`^${both(type)}`));
			}
			await page
				.getByRole("checkbox", {
					name: new RegExp(`^(?=.*requir)${both("Person")}`, "i"),
				})
				.click();
			await expect
				.poll(() => urlCriteria().c)
				.toEqual(["entity:1", "entity!:2", "text:x"]);
			await remove("Organization").click();
			await expect
				.poll(() => urlCriteria().c)
				.toEqual(["entity!:2", "text:x"]);
		});
	});
});
