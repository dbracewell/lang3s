import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import {
	afterEach,
	beforeAll,
	beforeEach,
	describe,
	expect,
	it,
	vi,
} from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import type {
	AnalyticsOverview,
	AnalyticsResponse,
	KbEntityListResponse,
	KbEntitySummary,
} from "#lib/clients/core/types.gen.ts";
import type { Permission } from "#lib/features/auth/permissions.ts";
import type {
	CurrentUser,
	UserContext,
} from "#lib/features/auth/user-context.ts";
import { CorpusOverview } from "#lib/features/overview/index.ts";

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

const USER_CONTEXT_KEY = Symbol.for("lang3s:user");
const SERVER_SECRET = "sqlalchemy.exc.OperationalError: secret dsn";

const TOTALS = "/analytics/overview";
const TOPICS = "/analytics/query";
const ENTITIES = "/kb/entities";
const ENTITY_TYPES = "/analytics/type_breakdown?kind=entity";
const EVENT_TYPES = "/analytics/type_breakdown?kind=event";
const NETWORK = "/analytics/kb_network";
const MATRIX = "/analytics/topic_entity_matrix";
/** The requests, by path and, where both panels use the same path, their `kind`. */
type Path =
	| typeof TOTALS
	| typeof TOPICS
	| typeof ENTITIES
	| typeof ENTITY_TYPES
	| typeof EVENT_TYPES
	| typeof NETWORK
	| typeof MATRIX;

// Tailwind is not loaded in component tests. A treemap needs a height, and may take it from these.
// The others place the panels, and let a wide chart scroll inside its own.
const LAYOUT_CSS = `
	.h-64 { height: 16rem; }
	.h-72 { height: 18rem; }
	.h-80 { height: 20rem; }
	.h-96 { height: 24rem; }
	.grid { display: grid; }
	.grid-cols-1 { grid-template-columns: repeat(1, minmax(0, 1fr)); }
	.\\@container { container-type: inline-size; }
	@container (min-width: 49rem) {
		.\\@\\[49rem\\]\\:grid-cols-2 {
			grid-template-columns: repeat(2, minmax(0, 1fr));
		}
		.\\@\\[49rem\\]\\:col-span-2 { grid-column: span 2 / span 2; }
	}
	.relative { position: relative; }
	.sticky { position: sticky; }
	.left-0 { left: 0; }
	.w-full { width: 100%; }
	.max-w-full { max-width: 100%; }
	.overflow-hidden { overflow: hidden; }
	.overflow-auto { overflow: auto; }
	.overflow-x-auto { overflow-x: auto; }
	.whitespace-nowrap { white-space: nowrap; }
	.sr-only {
		position: absolute; width: 1px; height: 1px; margin: -1px;
		overflow: hidden; clip-path: inset(50%); white-space: nowrap;
	}
`;

const TILES = ["Documents", "Sentences", "Entities", "Events"];
const PANELS = [
	"Corpus size",
	"Start here",
	"Top topics",
	"Top entities",
	"Entity types",
	"Event types",
	"Entity network",
	"Topics and entities",
	"Coverage",
];

const TOTALS_BODY: AnalyticsOverview = {
	document_count: 1200,
	sentence_count: 1000,
	entity_mention_count: 54321,
	event_mention_count: 6789,
	kb_entity_count: 2345,
	topic_sentence_count: 820,
	kb_eligible_mention_count: 40000,
	kb_linked_mention_count: 10000,
};

// Neither list is sorted by value or name, so a chart that sorts again is caught.
const TOPICS_BODY: AnalyticsResponse = {
	items: [
		{ display: "Trade", value: 300 },
		{ display: "Climate", value: 450 },
		{ display: "Health", value: 70 },
	],
};

const ENTITIES_BODY: KbEntityListResponse = {
	items: [
		entity(102, "Jane Doe", "Person", "GREEN", 7),
		entity(101, "Acme Corp", "Organization", "AMBER", 1400),
		entity(103, "John Roe", "Person", "GREEN", 3),
	],
};

const ENTITY_TYPES_BODY = [
	typeNode("ALL.Entity", null, "Entity", 0),
	typeNode("ALL.Entity.Organization", "ALL.Entity", "Organization", 3000),
	typeNode(
		"ALL.Entity.Organization.Company",
		"ALL.Entity.Organization",
		"Company",
		2000,
	),
];

const EVENT_TYPES_BODY = [
	typeNode("ALL", null, "ALL", 0),
	typeNode("ALL.Event", "ALL", "Event", 0),
	typeNode("ALL.Event.Attack", "ALL.Event", "Attack", 4000),
	typeNode("ALL.Event.Meeting", "ALL.Event", "Meeting", 1000),
];

const NETWORK_BODY = {
	nodes: [
		networkNode(101, "Acme Corp", "Organization", 1400),
		networkNode(102, "Jane Doe", "Person", 70),
		networkNode(103, "John Roe", "Person", 30),
	],
	edges: [{ source: 101, target: 102, shared_sentence_count: 12 }],
};

const MATRIX_BODY = {
	topics: ["Trade", "Climate"],
	entities: [
		{ kb_id: 102, name: "Jane Doe" },
		{ kb_id: 101, name: "Acme Corp" },
	],
	cells: [
		{ topic: "Climate", kb_id: 101, sentence_count: 1200 },
		{ topic: "Trade", kb_id: 102, sentence_count: 5 },
		{ topic: "Trade", kb_id: 101, sentence_count: 31 },
	],
};

function networkNode(id: number, name: string, type: string, mentions: number) {
	return {
		kb_id: id,
		name,
		ontology_name: type,
		color: "GREEN",
		mention_count: mentions,
	};
}

function typeNode(
	path: string,
	parent: string | null,
	name: string,
	mentions: number,
) {
	return {
		path,
		parent_path: parent,
		name,
		color: "GREEN",
		mention_count: mentions,
	};
}

function entity(
	id: number,
	name: string,
	type: string,
	color: string,
	mentions: number,
): KbEntitySummary {
	return {
		id,
		canonical_name: name,
		ontology_path: "ALL.Entity",
		ontology_name: type,
		color,
		mention_count: mentions,
		document_count: 1,
	};
}

let requests: { path: string; params: [string, string][] }[] = [];
let responders: Record<Path, () => Response | Promise<Response>>;
let queryClient: QueryClient;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

const fail = () => json({ code: 500, reason: SERVER_SECRET }, 500);
const respondOk = () => ({
	[TOTALS]: () => json(TOTALS_BODY),
	[TOPICS]: () => json(TOPICS_BODY),
	[ENTITIES]: () => json(ENTITIES_BODY),
	[ENTITY_TYPES]: () => json(ENTITY_TYPES_BODY),
	[EVENT_TYPES]: () => json(EVENT_TYPES_BODY),
	[NETWORK]: () => json(NETWORK_BODY),
	[MATRIX]: () => json(MATRIX_BODY),
});

function renderOverview(permissions: readonly Permission[] = []): Element {
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	const user: UserContext = {
		current: { id: "user-1", role: "analyst" } as unknown as CurrentUser,
		permissions,
		can: (permission) => permissions.includes(permission),
	};
	const { container } = render(QueryClientProvider, {
		props: { client: queryClient, children: CorpusOverview as never },
		context: new Map([[USER_CONTEXT_KEY, user]]),
	});
	// The charts size themselves from their parent.
	(container as HTMLElement).style.width = "360px";
	return container;
}

const text = (element: Element | null | undefined) =>
	element?.textContent?.replace(/\s+/g, " ").trim() ?? "";

/** The card whose `slot` element reads exactly `name`. */
function card(slot: string, name: string): Element | undefined {
	return [...document.querySelectorAll('[data-slot="card"]')].find(
		(element) =>
			text(element.querySelector(`[data-slot="${slot}"]`)) === name,
	);
}
const panel = (title: string) => card("card-title", title);
const tile = (label: string) => card("card-description", label);

function panelState(title: string): string {
	const element = panel(title);
	if (!element) return "absent";
	if (element.querySelector('[data-slot="skeleton"]')) return "loading";
	if (element.querySelector('[role="alert"]')) return "error";
	if (element.querySelector('[data-slot="empty"]')) return "empty";
	return "ready";
}

/** The suggestions in "Start here", in order: the sentence of each link, or "loading". */
const suggestions = () =>
	[
		...(panel("Start here")?.querySelectorAll(
			'a, [data-slot="skeleton"]',
		) ?? []),
	].map((element) => (element.matches("a") ? text(element) : "loading"));

/** The state of the page: "Corpus size" is only there while the tiles are not. */
function pageState(): Record<string, unknown> {
	return {
		tiles: TILES.filter((label) => tile(label)).length,
		...Object.fromEntries(
			PANELS.map((title) => [title, panelState(title)]),
		),
		suggestions: suggestions(),
	};
}

/** The suggestions in order, by the request each one takes its data from. */
const SUGGESTIONS: [Path, string][] = [
	[TOPICS, "The largest topic is Climate, with 450 sentences."],
	[ENTITIES, "The most mentioned entity is Acme Corp, with 1,400 mentions."],
	[
		NETWORK,
		"Among the top entities, Acme Corp and Jane Doe share the most sentences: 12.",
	],
	[
		ENTITY_TYPES,
		"The most common entity type is Organization, with 3,000 direct mentions.",
	],
];

const LOADED = {
	tiles: 4,
	"Corpus size": "absent",
	"Start here": "ready",
	"Top topics": "ready",
	"Top entities": "ready",
	"Entity types": "ready",
	"Event types": "ready",
	"Entity network": "ready",
	"Topics and entities": "ready",
	Coverage: "ready",
	suggestions: SUGGESTIONS.map(([, sentence]) => sentence),
};

/** The suggestions when only the request to `path` is loading, or gives nothing to suggest. */
const suggestionsWhen = (path: Path, state: "loading" | "error" | "empty") =>
	SUGGESTIONS.flatMap(([source, sentence]) => {
		if (source !== path) return [sentence];
		return state === "loading" ? ["loading"] : [];
	});

/** The page when only the request to `path` is still loading or failed. */
function pageStateWhen(path: Path, state: "loading" | "error") {
	const suggestions = suggestionsWhen(path, state);
	const panels = {
		[TOTALS]: {
			...LOADED,
			tiles: 0,
			"Corpus size": state,
			Coverage: state,
		},
		[TOPICS]: { ...LOADED, "Top topics": state },
		[ENTITIES]: { ...LOADED, "Top entities": state },
		[ENTITY_TYPES]: { ...LOADED, "Entity types": state },
		[EVENT_TYPES]: { ...LOADED, "Event types": state },
		[NETWORK]: { ...LOADED, "Entity network": state },
		[MATRIX]: { ...LOADED, "Topics and entities": state },
	}[path];
	return {
		...panels,
		"Start here": suggestions.includes("loading") ? "loading" : "ready",
		suggestions,
	};
}

const rows = (title: string) =>
	page.getByRole("list", { name: title, exact: true }).getByRole("listitem");
const rowTexts = (title: string) => rows(title).elements().map(text);

const paramsOf = (path: Path) =>
	requests
		.filter((request) => request.path === path)
		.map(({ params }) => Object.fromEntries(params));

const legend = (title: string) =>
	panel(title)?.querySelector('[data-slot="bar-chart-legend"]');

/** The cells of the topic and entity table, by row. */
const matrixRows = () =>
	[...(panel("Topics and entities")?.querySelectorAll("tr") ?? [])]
		.map((row) => [
			...row.querySelectorAll<HTMLElement>('[data-slot="heatmap-cell"]'),
		])
		.filter((cells) => cells.length > 0);

const tooltipText = () =>
	text(document.querySelector('[data-slot="tooltip-content"]'));

describe("CorpusOverview", () => {
	beforeAll(() => {
		const style = document.createElement("style");
		style.textContent = LAYOUT_CSS;
		document.head.append(style);
	});

	beforeEach(() => {
		requests = [];
		responders = respondOk();
		vi.stubGlobal(
			"fetch",
			vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
				const url = new URL(new Request(input, init).url);
				const kind = url.searchParams.get("kind");
				const path =
					url.pathname.replace("/api/py", "") +
					(kind === null ? "" : `?kind=${kind}`);
				requests.push({ path, params: [...url.searchParams] });
				return (responders[path as Path] ?? fail)();
			}),
		);
	});

	afterEach(() => {
		queryClient?.clear();
		vi.unstubAllGlobals();
		document.documentElement.removeAttribute("style");
	});

	it("shows the four totals, linking only documents and entities", async () => {
		renderOverview();

		await expect
			.element(
				page.getByRole("heading", {
					name: "Corpus overview",
					level: 1,
				}),
			)
			.toBeVisible();
		await expect.poll(pageState).toEqual(LOADED);

		const tiles = TILES.map((label) => [
			label,
			text(tile(label)?.querySelector('[data-slot="card-title"]')),
			tile(label)?.closest("a")?.getAttribute("href"),
		]);
		expect(tiles).toEqual([
			["Documents", "1,200", "/documents"],
			["Sentences", "1,000", undefined],
			["Entities", "2,345", "/kb"],
			["Events", "6,789", undefined],
		]);
		expect(text(tile("Entities"))).toMatch(/54,321.*mentions/);
	});

	it("suggests where to start between the tiles and the charts, over the full width, without extra requests", async () => {
		const container = renderOverview();
		(container as HTMLElement).style.width = "1000px";

		await expect.poll(pageState).toEqual(LOADED);
		const titles = [
			...document.querySelectorAll('[data-slot="card-title"]'),
		].map(text);
		// The title of a tile is its value.
		expect(titles.slice(3, 6)).toEqual([
			"6,789",
			"Start here",
			"Top topics",
		]);
		const widthOf = (title: string) =>
			panel(title)!.getBoundingClientRect().width;
		await expect
			.poll(() => widthOf("Start here"))
			.toBeGreaterThan(1.5 * widthOf("Top topics"));

		// Each list item is one link, with nothing around it.
		expect(rowTexts("Start here")).toEqual(LOADED.suggestions);
		const targets = rows("Start here")
			.getByRole("link")
			.elements()
			.map((link) => {
				const url = new URL(
					link.getAttribute("href")!,
					"http://localhost",
				);
				return [url.pathname, Object.fromEntries(url.searchParams)];
			});
		expect(targets).toEqual([
			["/documents", { topic: "Climate" }],
			["/kb/101", {}],
			["/kb/101", {}],
			["/kb", { nodes: '["ALL.Entity.Organization"]' }],
		]);
		expect(requests.map(({ path }) => path).sort()).toEqual(
			Object.keys(respondOk()).sort(),
		);
	});

	it("hides the suggestions only once all their requests have finished with nothing to suggest", async () => {
		let finish = (_response: Response) => {};
		responders[TOPICS] = fail;
		responders[ENTITIES] = () => json({ items: [] });
		responders[NETWORK] = () => json({ ...NETWORK_BODY, edges: [] });
		responders[ENTITY_TYPES] = () =>
			new Promise<Response>((resolve) => (finish = resolve));
		renderOverview();

		const nothing = {
			...LOADED,
			"Top topics": "error",
			"Top entities": "empty",
			"Entity network": "empty",
		};
		await expect.poll(pageState).toEqual({
			...nothing,
			"Entity types": "loading",
			"Start here": "loading",
			suggestions: ["loading"],
		});

		finish(json([]));
		await expect.poll(pageState).toEqual({
			...nothing,
			"Entity types": "empty",
			"Start here": "absent",
			suggestions: [],
		});
	});

	it("shows markup in the suggested names as text, and links the exact topic", async () => {
		const markup = (name: string) =>
			`<img src=x onerror="alert(1)"> R&D #1 a+b 50% ${name}`;
		responders[TOPICS] = () =>
			json({ items: [{ display: markup("Topic"), value: 2 }] });
		responders[ENTITIES] = () =>
			json({ items: [entity(1, markup("Entity"), "Person", "RED", 2)] });
		responders[NETWORK] = () =>
			json({
				nodes: [
					networkNode(1, markup("First"), "Person", 3),
					networkNode(2, markup("Second"), "Person", 2),
				],
				edges: [{ source: 1, target: 2, shared_sentence_count: 2 }],
			});
		responders[ENTITY_TYPES] = () =>
			json([typeNode("ALL.Type", null, markup("Type"), 2)]);
		renderOverview();

		await expect
			.poll(suggestions)
			.toEqual([
				`The largest topic is ${markup("Topic")}, with 2 sentences.`,
				`The most mentioned entity is ${markup("Entity")}, with 2 mentions.`,
				`Among the top entities, ${markup("First")} and ${markup("Second")} share the most sentences: 2.`,
				`The most common entity type is ${markup("Type")}, with 2 direct mentions.`,
			]);
		expect(panel("Start here")?.querySelector("img")).toBeNull();
		const href = panel("Start here")!
			.querySelector("a")!
			.getAttribute("href")!;
		const { searchParams, hash } = new URL(href, "http://localhost");
		expect([[...searchParams], hash]).toEqual([
			[["topic", markup("Topic")]],
			"",
		]);
	});

	it("requests the top 10 topics by sentence count and keeps their order", async () => {
		renderOverview();

		await expect
			.poll(() => rowTexts("Top topics"))
			.toEqual(["Trade 300", "Climate 450", "Health 70"]);
		expect(paramsOf(TOPICS)).toEqual([
			{ category: "topic", value: "sentence_count", limit: "10" },
		]);
	});

	it("links each topic to its documents by its raw name, unless the name is too long to filter by", async () => {
		// Two UTF-16 units each, but the API counts characters.
		const longest = "\u{1D11E}".repeat(255);
		const names = [
			"Trade",
			"R&D #1 a+b 50%",
			"Cli\u202Emate\u0007",
			longest,
		];
		responders[TOPICS] = () =>
			json({
				items: [...names, "x".repeat(256)].map((display) => ({
					display,
					value: 1,
				})),
			});
		renderOverview();

		await expect.poll(() => rowTexts("Top topics")).toHaveLength(5);
		const targets = rows("Top topics")
			.elements()
			.map((row) => {
				const href = row.querySelector("a")?.getAttribute("href");
				if (!href) return null;
				const url = new URL(href, "http://localhost");
				return [url.pathname, [...url.searchParams], url.hash];
			});
		expect(targets).toEqual([
			...names.map((name) => ["/documents", [["topic", name]], ""]),
			null,
		]);
	});

	it("requests the top 10 KB entities by mentions and links, groups and colours them", async () => {
		const [green, amber] = ["rgb(1, 2, 3)", "rgb(4, 5, 6)"];
		document.documentElement.style.setProperty("--color-green-500", green);
		document.documentElement.style.setProperty("--color-amber-500", amber);
		renderOverview();

		await expect
			.poll(() => rowTexts("Top entities"))
			.toEqual(["Jane Doe 7", "Acme Corp 1,400", "John Roe 3"]);
		expect(paramsOf(ENTITIES)).toEqual([
			{ order_by: "mention_count", limit: "10" },
		]);
		const links = rows("Top entities").getByRole("link").elements();
		expect(links.map((link) => link.getAttribute("href"))).toEqual([
			"/kb/102",
			"/kb/101",
			"/kb/103",
		]);
		expect(text(legend("Top entities"))).toMatch(/^Person ?Organization$/);
		await expect
			.poll(() =>
				[
					...(panel("Top entities")?.querySelectorAll(
						'[data-slot="bar-chart-bar"]',
					) ?? []),
				].map((bar) => getComputedStyle(bar).fill),
			)
			.toEqual([green, amber, green]);
	});

	it("links each entity type to the KB filtered to that type, also from a general cell", async () => {
		renderOverview();

		await expect
			.poll(() => rows("Entity types").elements())
			.toHaveLength(2);
		for (const [label, count, path] of [
			["Organization (general)", "3,000", "ALL.Entity.Organization"],
			["Company", "2,000", "ALL.Entity.Organization.Company"],
		]) {
			const link = rows("Entity types").getByRole("link", {
				name: label,
			});
			await expect
				.element(link)
				.toHaveAccessibleName(expect.stringContaining(count));
			const url = new URL(
				link.element().getAttribute("href")!,
				"http://localhost",
			);
			expect(url.pathname).toBe("/kb");
			// The KB page reads `nodes` as a JSON array.
			expect([...url.searchParams.keys()]).toEqual(["nodes"]);
			expect(JSON.parse(url.searchParams.get("nodes")!)).toEqual([path]);
		}
	});

	it("shows the mapped event types without links", async () => {
		renderOverview();

		await expect.poll(() => rows("Event types").elements()).toHaveLength(2);
		for (const [label, count] of [
			["Attack", "4,000"],
			["Meeting", "1,000"],
		]) {
			await expect
				.element(
					rows("Event types").getByRole("button", { name: label }),
				)
				.toHaveAccessibleName(expect.stringContaining(count));
		}
		expect(rows("Event types").getByRole("link").elements()).toEqual([]);
		// The "Events" tile also counts unmapped events, so the panel says that it doesn't.
		expect(text(panel("Event types"))).toContain(
			"Mapped events, by number of mentions",
		);
	});

	it("shows the entity network, then topics and entities, then coverage, and links each node to its KB page", async () => {
		renderOverview();

		await expect.poll(pageState).toEqual(LOADED);
		const titles = [
			...document.querySelectorAll('[data-slot="card-title"]'),
		].map(text);
		expect(titles.slice(-3)).toEqual([
			"Entity network",
			"Topics and entities",
			"Coverage",
		]);
		const inNetwork = (slot: string) => [
			...panel("Entity network")!.querySelectorAll(
				`[data-slot="${slot}"]`,
			),
		];
		await expect
			.poll(() =>
				inNetwork("network-node")
					.map((node) => node.closest("a") ?? node.querySelector("a"))
					.map((link) => link?.getAttribute("href"))
					.sort(),
			)
			.toEqual(["/kb/101", "/kb/102", "/kb/103"]);
		expect(inNetwork("network-edge")).toHaveLength(1);
	});

	it("shows the shared sentences of the top 10 topics and entities, over the full width", async () => {
		const container = renderOverview();
		(container as HTMLElement).style.width = "1000px";

		await expect.poll(pageState).toEqual(LOADED);
		const [request, ...others] = paramsOf(MATRIX);
		expect(others).toEqual([]);
		// 10 is also the default.
		expect({ topics: "10", entities: "10", ...request }).toEqual({
			topics: "10",
			entities: "10",
		});
		const widthOf = (title: string) =>
			panel(title)!.getBoundingClientRect().width;
		await expect
			.poll(() => widthOf("Topics and entities"))
			.toBeGreaterThan(1.5 * widthOf("Top topics"));

		const heatmap = page.getByRole("table", {
			name: "Topics and entities",
			exact: true,
		});
		const headers = (role: "rowheader" | "columnheader") =>
			heatmap.getByRole(role).elements().map(text).slice(-2);
		expect(headers("rowheader")).toEqual(["Trade", "Climate"]);
		expect(headers("columnheader")).toEqual(["Jane Doe", "Acme Corp"]);
		for (const [row, names] of [
			["5", "31"],
			["No shared sentences", "1,200"],
		].entries()) {
			for (const [column, name] of names.entries()) {
				await expect
					.element(matrixRows()[row][column])
					.toHaveAccessibleName(expect.stringContaining(name));
			}
		}
	});

	it("links each pair to the documents with both, unless the topic is too long to filter by", async () => {
		const topics = [
			"R&D #1 a+b 50%",
			"Cli\u202Emate\u0007",
			"x".repeat(256),
		];
		responders[MATRIX] = () =>
			json({
				topics,
				entities: [{ kb_id: 101, name: "Acme Corp" }],
				cells: topics.map((topic) => ({
					topic,
					kb_id: 101,
					sentence_count: 1,
				})),
			});
		renderOverview();

		await expect.poll(matrixRows).toHaveLength(3);
		const targets = matrixRows().map(([cell]) => {
			const href = cell.getAttribute("href");
			if (!href) return null;
			const url = new URL(href, "http://localhost");
			return [
				url.pathname,
				Object.fromEntries(url.searchParams),
				url.hash,
			];
		});
		expect(targets).toEqual([
			["/documents", { topic: topics[0], kb_id: "101" }, ""],
			["/documents", { topic: topics[1], kb_id: "101" }, ""],
			null,
		]);
	});

	it("scrolls a wide topic and entity table inside its panel on a narrow screen", async () => {
		const name = (kind: string, index: number) =>
			`${kind} ${index} ${"with a long name ".repeat(4)}`;
		const indexes = Array.from({ length: 20 }, (_, index) => index);
		const topics = indexes.map((index) => name("Topic", index));
		responders[MATRIX] = () =>
			json({
				topics,
				entities: indexes.map((index) => ({
					kb_id: index,
					name: name("Entity", index),
				})),
				cells: topics.map((topic, index) => ({
					topic,
					kb_id: index,
					sentence_count: 1 + index,
				})),
			});
		await page.viewport(375, 800);
		try {
			const container = renderOverview() as HTMLElement;
			container.style.width = "auto";

			await expect.poll(pageState).toEqual(LOADED);
			const element = panel("Topics and entities")!;
			const scrolls = () =>
				[...element.querySelectorAll("*")].some(
					(item) =>
						item.scrollWidth > item.clientWidth + 1 &&
						["auto", "scroll"].includes(
							getComputedStyle(item).overflowX,
						),
				);
			await expect.poll(scrolls).toBe(true);
			const root = document.documentElement;
			expect(root.scrollWidth).toBeLessThanOrEqual(root.clientWidth);
			expect(element.getBoundingClientRect().right).toBeLessThanOrEqual(
				root.clientWidth,
			);
		} finally {
			await page.viewport(414, 896);
		}
	});

	it.each<[string, Partial<AnalyticsOverview>, string[], string[]]>([
		[
			"both percentages with their counts",
			{},
			["82%", "820 of 1,000 sentences"],
			["25%", "10,000 of 40,000 mentions"],
		],
		[
			"no sentence percentage without sentences",
			{ sentence_count: 0, topic_sentence_count: 0 },
			["Not available"],
			["25%", "10,000 of 40,000 mentions"],
		],
		[
			"no mention percentage without eligible mentions",
			{ kb_eligible_mention_count: 0, kb_linked_mention_count: 0 },
			["82%", "820 of 1,000 sentences"],
			["Not available"],
		],
	])("shows coverage: %s", async (_name, totals, sentences, mentions) => {
		responders[TOTALS] = () => json({ ...TOTALS_BODY, ...totals });
		renderOverview();

		await expect.poll(() => panelState("Coverage")).toBe("ready");
		// Each label comes before its own figures.
		const [, sentenceLine, mentionLine] = text(panel("Coverage")).split(
			/Sentences with a topic|Mentions linked to the KB/,
		);
		for (const [line, expected] of [
			[sentenceLine, sentences],
			[mentionLine, mentions],
		] as const) {
			for (const part of expected) {
				expect(line).toContain(part);
			}
			expect(line.includes("%")).toBe(
				!expected.includes("Not available"),
			);
			expect(line.includes("Not available")).toBe(
				expected.includes("Not available"),
			);
		}
	});

	it.each<[string, Permission[], string[]]>([
		[
			"with a link to add documents for job creators",
			["job:create"],
			["/system/jobs"],
		],
		["without a link for other users", ["job:list"], []],
	])(
		"replaces all tiles and panels when there are no documents, %s",
		async (_name, permissions, hrefs) => {
			// The other requests still give data, so a panel outside the replaced part would show.
			responders[TOTALS] = () =>
				json(
					Object.fromEntries(
						Object.keys(TOTALS_BODY).map((key) => [key, 0]),
					),
				);
			const container = renderOverview(permissions);

			await expect
				.element(page.getByText("No analysed documents yet"))
				.toBeVisible();
			expect(pageState()).toEqual({
				tiles: 0,
				"Corpus size": "absent",
				"Start here": "absent",
				"Top topics": "absent",
				"Top entities": "absent",
				"Entity types": "absent",
				"Event types": "absent",
				"Entity network": "absent",
				"Topics and entities": "absent",
				Coverage: "absent",
				suggestions: [],
			});
			expect(
				[...container.querySelectorAll("a")].map((link) =>
					link.getAttribute("href"),
				),
			).toEqual(hrefs);
		},
	);

	it.each<[string, Path, unknown, string]>([
		["Top topics", TOPICS, { items: [] }, "No topics yet."],
		["Top entities", ENTITIES, { items: [] }, "No KB entities yet."],
		["Entity types", ENTITY_TYPES, [], "No entity types yet."],
		["Event types", EVENT_TYPES, [], "No mapped events yet."],
		// Entities without connections are not a network.
		[
			"Entity network",
			NETWORK,
			{ ...NETWORK_BODY, edges: [] },
			"No connected entities yet.",
		],
		// Topics and entities that share no sentence make an empty table.
		[
			"Topics and entities",
			MATRIX,
			{ ...MATRIX_BODY, cells: [] },
			"No topics with KB entities yet.",
		],
	])(
		"shows an empty message only in %s when it has nothing to show",
		async (title, path, body, message) => {
			responders[path] = () => json(body);
			renderOverview();

			await expect.poll(pageState).toEqual({
				...LOADED,
				[title]: "empty",
				suggestions: suggestionsWhen(path, "empty"),
			});
			expect(text(panel(title))).toContain(message);
		},
	);

	it.each<Path>([
		TOTALS,
		TOPICS,
		ENTITIES,
		ENTITY_TYPES,
		EVENT_TYPES,
		NETWORK,
		MATRIX,
	])("shows everything else while %s is still loading", async (path) => {
		responders[path] = () => new Promise<Response>(() => {});
		renderOverview();

		await expect.poll(pageState).toEqual(pageStateWhen(path, "loading"));
	});

	it.each<[string, Path, string]>([
		["Corpus size", TOTALS, "Could not load the corpus size."],
		["Coverage", TOTALS, "Could not load coverage."],
		["Top topics", TOPICS, "Could not load topics."],
		["Top entities", ENTITIES, "Could not load KB entities."],
		["Entity types", ENTITY_TYPES, "Could not load entity types."],
		["Event types", EVENT_TYPES, "Could not load event types."],
		["Entity network", NETWORK, "Could not load the entity network."],
		["Topics and entities", MATRIX, "Could not load topics and entities."],
	])(
		"limits a failure to its panels and recovers with Retry in %s",
		async (title, path, message) => {
			responders[path] = fail;
			const container = renderOverview();

			await expect.poll(pageState).toEqual(pageStateWhen(path, "error"));
			expect(text(panel(title))).toContain(message);
			expect(container.textContent).not.toContain(SERVER_SECRET);

			responders[path] = respondOk()[path];
			requests = [];
			const retry = [
				...(panel(title)?.querySelectorAll("button") ?? []),
			].find((button) => text(button) === "Retry");
			expect(retry).toBeDefined();
			retry?.click();

			await expect.poll(pageState).toEqual(LOADED);
			expect(requests.map((request) => request.path)).toEqual([path]);
		},
	);

	it("keeps the loaded data when a background refresh fails", async () => {
		const container = renderOverview();
		await expect.poll(pageState).toEqual(LOADED);

		responders = {
			[TOTALS]: fail,
			[TOPICS]: fail,
			[ENTITIES]: fail,
			[ENTITY_TYPES]: fail,
			[EVENT_TYPES]: fail,
			[NETWORK]: fail,
			[MATRIX]: fail,
		};
		await queryClient.invalidateQueries();
		expect(
			queryClient
				.getQueryCache()
				.getAll()
				.map((query) => query.state.status),
		).toEqual(Array(7).fill("error"));
		// Nothing should change, so give a wrong update time to reach the page.
		await new Promise((resolve) => setTimeout(resolve, 100));

		expect(pageState()).toEqual(LOADED);
		expect(container.textContent).not.toContain(SERVER_SECRET);
	});

	it("strips control and bidi characters from labels, tooltips and the legend", async () => {
		const unsafeIn = (value: string | null) =>
			["\u0000", "\u0007", "\u202E", "\u2066"].filter((character) =>
				value?.includes(character),
			);
		responders[TOPICS] = () =>
			json({ items: [{ display: "Cli\u202Emate\u0007", value: 2 }] });
		responders[ENTITIES] = () =>
			json({
				items: [
					entity(
						1,
						"Ac\u2066me",
						"Organ\u202Eization\u0000",
						"RED",
						5,
					),
				],
			});
		responders[NETWORK] = () =>
			json({
				...NETWORK_BODY,
				nodes: [
					networkNode(101, "Ac\u2066me", "Organ\u202Eization", 5),
					networkNode(102, "Jane\u0007", "Per\u0000son", 5),
				],
			});
		responders[MATRIX] = () =>
			json({
				topics: ["Cli\u202Emate\u0007"],
				entities: [{ kb_id: 1, name: "Ac\u2066me" }],
				cells: [
					{
						topic: "Cli\u202Emate\u0007",
						kb_id: 1,
						sentence_count: 2,
					},
				],
			});
		const container = renderOverview();

		await expect.poll(() => panelState("Entity network")).toBe("ready");
		await expect.poll(matrixRows).toHaveLength(1);
		await expect.poll(() => rowTexts("Top topics")).toEqual(["Climate 2"]);
		await expect.poll(() => rowTexts("Top entities")).toEqual(["Acme 5"]);
		expect(text(legend("Top entities"))).toBe("Organization");
		expect(unsafeIn(container.textContent)).toEqual([]);
		expect(unsafeIn(matrixRows()[0][0].getAttribute("aria-label"))).toEqual(
			[],
		);

		for (const [title, label, shown] of [
			["Top topics", "Climate", ["Climate"]],
			["Top entities", "Acme", ["Acme", "Organization"]],
		] as const) {
			await rows(title).getByText(label, { exact: true }).hover();
			for (const part of shown) {
				await expect.poll(tooltipText).toContain(part);
			}
			expect(unsafeIn(tooltipText())).toEqual([]);
		}
	});
});
