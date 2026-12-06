import { QueryClient, QueryClientProvider } from "@tanstack/svelte-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import CooccurrenceExplorer from "#lib/features/analytics/components/cooccurrence-explorer.svelte";
import * as analytics from "#lib/features/analytics/index.ts";
import { CooccurrenceExplorer as BarrelExplorer } from "#lib/features/analytics/index.ts";

// Story 080-analytics-cooccurrence-page-two-axis. `fetch` is stubbed, so the real generated client and `#lib/api.ts`
// run; the tests assert on request URLs and query parameters, not on generated function names.
//
// Accessible names (each is unique on the page, so the tests use `exact: true` throughout):
//   axis groups      role=group "Rows" and "Columns" (e.g. a fieldset with that legend)
//   per axis <A>     "<A> category" (native select), "<A> key" (native select, metadata categories only),
//                    radios "<A> all nodes" / "<A> specific nodes", inputs "<A> node path N",
//                    buttons "<A> add path" and "<A> remove path N"       where <A> is "Rows" or "Columns"
//   shared           "Unit" (native select, exactly one), "Minimum count" (text input)
//   paging           text "Rows X of Y" with buttons "Previous rows" / "Next rows";
//                    text "Columns X of Y" with buttons "Previous columns" / "Next columns"
//   heatmap          the table that has row headers (`th[scope=row]`); rows are its `tbody tr`
//
//   criterion 1: the explorer calls GET /analytics/cooccurrence (not /analytics/annotations/cooccurrence). There are
//                no "By", "Top" or "Type" controls and no request sends by, top or type (nor row_limit/col_limit:
//                the page sizes are the API defaults). The barrel exports CooccurrenceExplorer and no longer exports
//                AnnotationCooccurrenceExplorer.
//   criterion 2: each axis has its own Category (four categories, no topic), Key (sorted names of its own metadata
//                source from GET /metadata, empty placeholder, no request until chosen, cleared when that axis's
//                category changes) and node controls (All / Specific, node paths sent trimmed as repeated
//                row_nodes / col_nodes, blank paths ignored, inline role=alert message tied to an invalid input,
//                no request while any path is invalid). All ids are unique. Defaults: both axes Ontology nodes /
//                All nodes, Unit Mentions, Minimum count 1; the first request sends row_category=node,
//                col_category=node, unit=mention, min_count=1, row_cursor=1 and col_cursor=1 explicitly. One Unit
//                select lists Mentions / Sentences / Documents and disables the units not allowed by BOTH
//                categories; a category change that makes the unit invalid selects the finest shared unit, and an
//                allowed unit is kept. "Minimum count" accepts a whole number of at least 1; an invalid value shows
//                an inline role=alert message ("... must be a whole number of at least 1.") tied to the input
//                (aria-invalid, aria-describedby), and no request is sent until it is fixed (like an invalid node
//                path).
//   criterion 3: the explorer draws the response's rows down the side and columns across the top, labelled with
//                `label`, and a missing cell shows 0 (see also `cooccurrence-heatmap.svelte.test.ts`).
//   criterion 4: "Rows X of Y" comes from row_cursor and rows.total_pages, "Columns X of Y" from col_cursor and
//                columns.total_pages. "Previous rows" / "Next rows" send rows.previous_cursor / rows.next_cursor as
//                row_cursor and leave col_cursor unchanged; "Previous columns" / "Next columns" send
//                columns.previous_cursor / columns.next_cursor as col_cursor and leave row_cursor unchanged. A
//                button is disabled when its cursor is null. Changing either category, key, node mode or paths, the
//                unit or the minimum count sends row_cursor=1 and col_cursor=1.
//   criterion 5: a 404 shows "No ontology node or metadata key has that name."; other errors (500, plain-text 502,
//                network failure) show the generic co-occurrence message without the body; either axis with no
//                items shows "No results." and no heatmap.
//
// Story 084-analytics-pages-topic-category (updates the story 080 "four categories, no topic" test):
//   criterion 1: both axes' Category selects offer "Topics" (`topic`) last; selecting it on an axis sends
//                row_category / col_category=topic with no row_key / col_key and no row_nodes / col_nodes (even after
//                that axis had Specific nodes with a path or a metadata key).
//   criterion 2: an axis with Topics hides its Key select and its node controls (the other axis keeps its own); the
//                shared Unit select disables Mentions, and a selected Mentions falls back to Sentences.
//   criterion 3: Topics on one axis with Document metadata on the other (either orientation) leaves only Documents
//                enabled, and the request sends unit=document.
//   criterion 4: heatmap row and column headers show topic labels, never the topic ids, as text.
//
// The generic message: the story says "keep the existing generic message" (the old explorer showed "Failed to load
// annotation co-occurrence.") while the approved plan says "Failed to load co-occurrence."; the tests accept either.

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

const COOC_PATH = "/api/py/analytics/cooccurrence";
const OLD_COOC_PATH = "/api/py/analytics/annotations/cooccurrence";
const METADATA_PATH = "/api/py/metadata";
const SECRET = "SECRET-psql-password-4f9a";
const ERROR_TEXT = /^Failed to load (annotation )?co-occurrence\.$/;
const NOT_FOUND_TEXT = "No ontology node or metadata key has that name.";
const EMPTY_TEXT = "No results.";
const NODE_MESSAGE =
	"Node must be labels of letters, digits, _ and - separated by ., at most 255 characters.";
const MIN_COUNT_MESSAGE =
	/^Min(imum)? count must be a whole number of at least 1\.$/;
const ALLOWED_PARAMS = new Set([
	"row_category",
	"row_key",
	"row_nodes",
	"col_category",
	"col_key",
	"col_nodes",
	"unit",
	"row_cursor",
	"col_cursor",
	"min_count",
]);

type Axis = "Rows" | "Columns";
type Item = { item: string; label: string; count: number };
type Cell = { row: string; column: string; count: number };
type PageOpts = {
	total?: number;
	total_pages?: number;
	next_cursor?: number | null;
	previous_cursor?: number | null;
};

let coocRequests: URL[] = [];
let metadataRequests = 0;
let otherRequests: string[] = [];
let responder: (url: URL) => Response | Promise<Response>;
let metadataResponder: () => Response | Promise<Response>;

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json" },
	});
}

function pageOf(
	items: Item[],
	{
		total = items.length,
		total_pages = items.length ? 1 : 0,
		next_cursor = null,
		previous_cursor = null,
	}: PageOpts = {},
) {
	return { items, total, total_pages, next_cursor, previous_cursor };
}

function cooc(
	rows: Item[],
	columns: Item[],
	cells: Cell[],
	rowsPage: PageOpts = {},
	columnsPage: PageOpts = {},
) {
	return {
		rows: pageOf(rows, rowsPage),
		columns: pageOf(columns, columnsPage),
		cells,
	};
}

const DEFAULT_ROWS: Item[] = [
	{ item: "ALL.Entity.Person", label: "Person", count: 30 },
	{ item: "ALL.Entity.Org", label: "Organization", count: 20 },
];
const DEFAULT_COLUMNS: Item[] = [
	{ item: "ALL.Entity.Place", label: "Place", count: 25 },
	{ item: "ALL.Event.Meeting", label: "Meeting", count: 5 },
];
const DEFAULT_CELLS: Cell[] = [
	{ row: "ALL.Entity.Person", column: "ALL.Entity.Place", count: 12 },
	{ row: "ALL.Entity.Org", column: "ALL.Event.Meeting", count: 4 },
	// Person / Meeting and Organization / Place are missing.
];

function defaultResponder(): Response {
	return json(cooc(DEFAULT_ROWS, DEFAULT_COLUMNS, DEFAULT_CELLS));
}

const ROW_PAGES = 3;
const COLUMN_PAGES = 4;

const rowCursorOf = (url: URL) => url.searchParams.get("row_cursor") ?? "1";
const colCursorOf = (url: URL) => url.searchParams.get("col_cursor") ?? "1";

/** Rows have 3 pages and columns 4; each response follows the requested cursors. */
function pagedResponder(url: URL): Response {
	const rc = Number(rowCursorOf(url));
	const cc = Number(colCursorOf(url));
	return json(
		cooc(
			[{ item: `row-${rc}`, label: `Row ${rc}`, count: rc }],
			[{ item: `col-${cc}`, label: `Col ${cc}`, count: cc }],
			[{ row: `row-${rc}`, column: `col-${cc}`, count: rc * 10 + cc }],
			{
				total: ROW_PAGES,
				total_pages: ROW_PAGES,
				next_cursor: rc < ROW_PAGES ? rc + 1 : null,
				previous_cursor: rc > 1 ? rc - 1 : null,
			},
			{
				total: COLUMN_PAGES,
				total_pages: COLUMN_PAGES,
				next_cursor: cc < COLUMN_PAGES ? cc + 1 : null,
				previous_cursor: cc > 1 ? cc - 1 : null,
			},
		),
	);
}

let nextId = 0;
function metadataEntry(
	source: "annotation" | "sentence" | "document",
	name: string,
) {
	nextId += 1;
	const id = `00000000-0000-4000-8000-${String(nextId).padStart(12, "0")}`;
	return [id, { id, source, name, data_type: "string" }] as const;
}

/** Names are registered out of order so the tests can check sorting. */
const METADATA = {
	annotations: Object.fromEntries([
		metadataEntry("annotation", "sentiment"),
		metadataEntry("annotation", "confidence"),
	]),
	sentences: Object.fromEntries([
		metadataEntry("sentence", "polarity"),
		metadataEntry("sentence", "length"),
	]),
	documents: Object.fromEntries([
		metadataEntry("document", "year"),
		metadataEntry("document", "author"),
		metadataEntry("document", "genre"),
	]),
};

function stubFetch() {
	coocRequests = [];
	metadataRequests = 0;
	otherRequests = [];
	vi.stubGlobal(
		"fetch",
		vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const request =
				input instanceof Request ? input : new Request(input, init);
			const url = new URL(request.url);
			if (request.method === "GET" && url.pathname === COOC_PATH) {
				coocRequests.push(url);
				return responder(url);
			}
			if (request.method === "GET" && url.pathname === METADATA_PATH) {
				metadataRequests += 1;
				return metadataResponder();
			}
			otherRequests.push(`${request.method} ${url.pathname}`);
			return json({ detail: "Unexpected request", code: 500 }, 500);
		}),
	);
}

const lastRequest = () => coocRequests[coocRequests.length - 1]!;
const param = (url: URL, name: string) => url.searchParams.get(name);
const rowNodesOf = (url: URL) => url.searchParams.getAll("row_nodes");
const colNodesOf = (url: URL) => url.searchParams.getAll("col_nodes");

/** Lets pending effects and fetches run, so "no new request" checks are meaningful. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 150));

let queryClient: QueryClient;

async function renderExplorer(component = CooccurrenceExplorer) {
	queryClient = new QueryClient({
		defaultOptions: { queries: { retry: false } },
	});
	return render(
		component,
		{},
		{ wrapper: QueryClientProvider, wrapperProps: { client: queryClient } },
	);
}

const exact = { exact: true } as const;
const axisGroup = (axis: Axis) =>
	page.getByRole("group", { name: axis, exact: true });
const categorySelect = (axis: Axis) =>
	page.getByLabelText(`${axis} category`, exact);
const keySelect = (axis: Axis) => page.getByLabelText(`${axis} key`, exact);
const allNodes = (axis: Axis) =>
	page.getByRole("radio", { name: `${axis} all nodes`, exact: true });
const specificNodes = (axis: Axis) =>
	page.getByRole("radio", { name: `${axis} specific nodes`, exact: true });
const pathInput = (axis: Axis, n: number) =>
	page.getByLabelText(`${axis} node path ${n}`, exact);
const addPath = (axis: Axis) =>
	page.getByRole("button", { name: `${axis} add path`, exact: true });
const removePath = (axis: Axis, n: number) =>
	page.getByRole("button", { name: `${axis} remove path ${n}`, exact: true });
const unitSelect = () => page.getByLabelText("Unit", exact);
const minCountInput = () => page.getByLabelText("Minimum count", exact);
const previousRows = () =>
	page.getByRole("button", { name: "Previous rows", exact: true });
const nextRows = () =>
	page.getByRole("button", { name: "Next rows", exact: true });
const previousColumns = () =>
	page.getByRole("button", { name: "Previous columns", exact: true });
const nextColumns = () =>
	page.getByRole("button", { name: "Next columns", exact: true });
const rowsPager = (x: number, y: number) =>
	page.getByText(`Rows ${x} of ${y}`, exact);
const columnsPager = (x: number, y: number) =>
	page.getByText(`Columns ${x} of ${y}`, exact);

function selectOptions(locator: ReturnType<typeof unitSelect>) {
	const select = locator.element() as HTMLSelectElement;
	return [...select.options].map((o) => ({
		value: o.value,
		text: o.textContent?.trim() ?? "",
		disabled: o.disabled,
	}));
}

const enabledUnits = () =>
	selectOptions(unitSelect())
		.filter((o) => !o.disabled)
		.map((o) => o.value);

const text = (el: Element | null) => el?.textContent?.trim() ?? "";

function heatmapTable(container: HTMLElement): HTMLTableElement | undefined {
	return [...container.querySelectorAll("table")].find(
		(table) => table.querySelector('th[scope="row"]') !== null,
	);
}

/** Each heatmap body row as [row header, ...cell texts]; [] when there is no heatmap. */
function grid(container: HTMLElement): string[][] {
	const table = heatmapTable(container);
	if (!table) {
		return [];
	}
	return [...table.querySelectorAll("tbody tr")].map((tr) => [
		text(tr.querySelector('th[scope="row"]')),
		...[...tr.querySelectorAll("td")].map(text),
	]);
}

function columnHeaders(container: HTMLElement): string[] {
	const table = heatmapTable(container);
	return table
		? [...table.querySelectorAll('thead th[scope="col"]')].map(text)
		: [];
}

async function waitForFirstRequest() {
	await expect.poll(() => coocRequests.length).toBeGreaterThanOrEqual(1);
}

/** Waits until the first response is rendered, so later request counts are stable. */
async function waitForHeatmap(container: HTMLElement) {
	await waitForFirstRequest();
	await expect.poll(() => grid(container).length).toBeGreaterThan(0);
}

/** Waits until the axis's Key select lists `name` (the metadata has loaded). */
async function waitForKey(axis: Axis, name: string) {
	await expect.element(keySelect(axis)).toBeVisible();
	await expect
		.poll(() => selectOptions(keySelect(axis)).map((o) => o.value))
		.toContain(name);
}

/** Chooses a metadata category and key on one axis, and waits for the request with that key. */
async function chooseKey(
	axis: Axis,
	category: string,
	key: string,
): Promise<void> {
	await categorySelect(axis).selectOptions(category);
	await waitForKey(axis, key);
	await keySelect(axis).selectOptions(key);
	const name = axis === "Rows" ? "row_key" : "col_key";
	await expect.poll(() => param(lastRequest(), name)).toBe(key);
}

function expectOnlyAllowedParams() {
	for (const url of coocRequests) {
		for (const name of url.searchParams.keys()) {
			expect(ALLOWED_PARAMS.has(name), `unexpected param ${name}`).toBe(
				true,
			);
		}
	}
}

beforeEach(() => {
	responder = defaultResponder;
	metadataResponder = () => json(METADATA);
	stubFetch();
});

afterEach(() => {
	vi.unstubAllGlobals();
	queryClient?.clear();
});

describe("CooccurrenceExplorer", () => {
	describe("barrel, endpoint and removed fields (criterion 1)", () => {
		it("is exported from the analytics feature barrel", async () => {
			expect(BarrelExplorer).toBe(CooccurrenceExplorer);
			await renderExplorer(BarrelExplorer);
			await expect.element(categorySelect("Rows")).toBeVisible();
		});

		it("the barrel no longer exports AnnotationCooccurrenceExplorer", () => {
			expect(analytics).not.toHaveProperty(
				"AnnotationCooccurrenceExplorer",
			);
		});

		it("calls GET /analytics/cooccurrence, not the old annotation co-occurrence endpoint", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			expect(coocRequests[0]!.pathname).toBe(COOC_PATH);
			expect(coocRequests[0]!.origin).toBe("http://backend.test");
			await settle();
			expect(otherRequests).not.toContain(`GET ${OLD_COOC_PATH}`);
		});

		it("has no By, Top or Type controls and no old Min count field", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			for (const label of ["By", "Top", "Type", "Min count"]) {
				expect(
					page.getByLabelText(label, exact).elements(),
				).toHaveLength(0);
			}
			expect(page.getByRole("checkbox").elements()).toHaveLength(0);
		});

		it("never sends by, top, type or a page size, whatever is chosen", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await specificNodes("Rows").click();
			await pathInput("Rows", 1).fill("ALL.Entity");
			await expect
				.poll(() => rowNodesOf(lastRequest()))
				.toEqual(["ALL.Entity"]);
			await minCountInput().fill("2");
			await expect
				.poll(() => param(lastRequest(), "min_count"))
				.toBe("2");
			await chooseKey("Columns", "document_metadata", "author");
			expectOnlyAllowedParams();
			for (const url of coocRequests) {
				for (const name of [
					"by",
					"top",
					"type",
					"row_limit",
					"col_limit",
					"limit",
					"cursor",
					"category",
				]) {
					expect(url.searchParams.has(name), name).toBe(false);
				}
			}
		});
	});

	describe("axis controls (criterion 2)", () => {
		it("has a Rows group and a Columns group, each with its own Category select", async () => {
			await renderExplorer();
			await expect.element(axisGroup("Rows")).toBeVisible();
			await expect.element(axisGroup("Columns")).toBeVisible();
			expect(
				axisGroup("Rows")
					.getByLabelText("Rows category", exact)
					.elements(),
			).toHaveLength(1);
			expect(
				axisGroup("Columns")
					.getByLabelText("Columns category", exact)
					.elements(),
			).toHaveLength(1);
			expect(
				axisGroup("Rows")
					.getByLabelText("Columns category", exact)
					.elements(),
			).toHaveLength(0);
		});

		it.each(["Rows", "Columns"] as const)(
			"offers the five categories with labels, Topics last, on %s (story 084, criterion 1)",
			async (axis) => {
				await renderExplorer();
				await expect.element(categorySelect(axis)).toBeVisible();
				expect(
					selectOptions(categorySelect(axis)).map(
						({ value, text }) => ({ value, text }),
					),
				).toEqual([
					{ value: "node", text: "Ontology nodes" },
					{
						value: "annotation_metadata",
						text: "Annotation metadata",
					},
					{ value: "sentence_metadata", text: "Sentence metadata" },
					{ value: "document_metadata", text: "Document metadata" },
					{ value: "topic", text: "Topics" },
				]);
			},
		);

		it("defaults both axes to Ontology nodes / All nodes, Unit to Mentions and Minimum count to 1", async () => {
			await renderExplorer();
			for (const axis of ["Rows", "Columns"] as const) {
				await expect.element(categorySelect(axis)).toHaveValue("node");
				await expect.element(allNodes(axis)).toBeChecked();
				await expect.element(specificNodes(axis)).not.toBeChecked();
			}
			await expect.element(unitSelect()).toHaveValue("mention");
			await expect.element(minCountInput()).toHaveValue("1");
		});

		it("sends the defaults first, with both cursors at 1", async () => {
			await renderExplorer();
			await waitForFirstRequest();
			const first = coocRequests[0]!;
			expect(param(first, "row_category")).toBe("node");
			expect(param(first, "col_category")).toBe("node");
			expect(param(first, "unit")).toBe("mention");
			expect(param(first, "min_count")).toBe("1");
			expect(param(first, "row_cursor")).toBe("1");
			expect(param(first, "col_cursor")).toBe("1");
			for (const name of [
				"row_key",
				"col_key",
				"row_nodes",
				"col_nodes",
			]) {
				expect(first.searchParams.has(name), name).toBe(false);
			}
		});

		it("gives every element a unique id with both axes showing node paths", async () => {
			const { container } = await renderExplorer();
			await specificNodes("Rows").click();
			await specificNodes("Columns").click();
			await addPath("Rows").click();
			await addPath("Columns").click();
			await expect.element(pathInput("Rows", 2)).toBeVisible();
			await expect.element(pathInput("Columns", 2)).toBeVisible();
			const ids = [...container.querySelectorAll("[id]")].map(
				(el) => el.id,
			);
			expect(ids.length).toBeGreaterThan(0);
			expect(new Set(ids).size).toBe(ids.length);
		});

		it("sends a different category on each axis: ontology node rows and document metadata columns", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await chooseKey("Columns", "document_metadata", "author");
			const sent = lastRequest();
			expect(param(sent, "row_category")).toBe("node");
			expect(param(sent, "col_category")).toBe("document_metadata");
			expect(param(sent, "col_key")).toBe("author");
			expect(sent.searchParams.has("row_key")).toBe(false);
			expect(sent.searchParams.has("col_nodes")).toBe(false);
			expect(param(sent, "unit")).toBe("document");
			await expect.element(categorySelect("Rows")).toHaveValue("node");
		});

		it("sends metadata on both axes with their own keys", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await chooseKey("Rows", "annotation_metadata", "sentiment");
			await chooseKey("Columns", "sentence_metadata", "polarity");
			const sent = lastRequest();
			expect(param(sent, "row_category")).toBe("annotation_metadata");
			expect(param(sent, "row_key")).toBe("sentiment");
			expect(param(sent, "col_category")).toBe("sentence_metadata");
			expect(param(sent, "col_key")).toBe("polarity");
			expect(param(sent, "unit")).toBe("sentence");
		});

		it("sends specific row nodes against all column nodes", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await specificNodes("Rows").click();
			await pathInput("Rows", 1).fill("  ALL.Entity  ");
			await expect
				.poll(() => rowNodesOf(lastRequest()))
				.toEqual(["ALL.Entity"]);
			await addPath("Rows").click();
			await pathInput("Rows", 2).fill("ALL.Event.Pre-Med");
			await expect
				.poll(() => rowNodesOf(lastRequest()))
				.toEqual(["ALL.Entity", "ALL.Event.Pre-Med"]);
			expect(colNodesOf(lastRequest())).toEqual([]);
			await expect.element(allNodes("Columns")).toBeChecked();
		});

		it("sends specific column nodes as repeated col_nodes, ignoring blank paths", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await specificNodes("Columns").click();
			await pathInput("Columns", 1).fill("ALL.Entity.Place");
			await addPath("Columns").click();
			await addPath("Columns").click();
			await pathInput("Columns", 3).fill("ALL.Event");
			await expect
				.poll(() => colNodesOf(lastRequest()))
				.toEqual(["ALL.Entity.Place", "ALL.Event"]);
			expect(rowNodesOf(lastRequest())).toEqual([]);
			expect(param(lastRequest(), "row_category")).toBe("node");
			expect(page.getByRole("alert").elements()).toHaveLength(0);
		});

		it("removes a path on one axis only", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await specificNodes("Rows").click();
			await pathInput("Rows", 1).fill("ALL.Entity");
			await specificNodes("Columns").click();
			await pathInput("Columns", 1).fill("ALL.Event");
			await addPath("Columns").click();
			await pathInput("Columns", 2).fill("ALL.Topic");
			await expect
				.poll(() => colNodesOf(lastRequest()))
				.toEqual(["ALL.Event", "ALL.Topic"]);

			await removePath("Columns", 1).click();
			await expect
				.poll(() => colNodesOf(lastRequest()))
				.toEqual(["ALL.Topic"]);
			expect(rowNodesOf(lastRequest())).toEqual(["ALL.Entity"]);
			await expect
				.element(pathInput("Rows", 1))
				.toHaveValue("ALL.Entity");
		});

		it("sends no request for Specific nodes on an axis until a path is entered", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			const before = coocRequests.length;
			await specificNodes("Columns").click();
			await expect.element(pathInput("Columns", 1)).toBeVisible();
			await settle();
			expect(coocRequests.length).toBe(before);
			expect(page.getByRole("alert").elements()).toHaveLength(0);

			await pathInput("Columns", 1).fill("ALL");
			await expect.poll(() => colNodesOf(lastRequest())).toEqual(["ALL"]);
		});

		it.each(["a..b", "ALL.", "ALL Entity", "ALL.Café"])(
			"shows the inline node message for row path %j and sends nothing until it is fixed",
			async (bad) => {
				const { container } = await renderExplorer();
				await waitForHeatmap(container);
				await specificNodes("Columns").click();
				await pathInput("Columns", 1).fill("ALL.Event");
				await expect
					.poll(() => colNodesOf(lastRequest()))
					.toEqual(["ALL.Event"]);
				await specificNodes("Rows").click();
				const before = coocRequests.length;

				await pathInput("Rows", 1).fill(bad);
				const alert = page.getByRole("alert");
				await expect.element(alert).toHaveTextContent(NODE_MESSAGE);
				await expect
					.element(pathInput("Rows", 1))
					.toHaveAttribute("aria-invalid", "true");
				const describedBy = pathInput("Rows", 1)
					.element()
					.getAttribute("aria-describedby");
				expect(describedBy).toBeTruthy();
				expect(alert.element().id).toBe(describedBy);
				await expect
					.element(pathInput("Rows", 1))
					.toHaveAccessibleDescription(NODE_MESSAGE);
				// The other axis's valid path is not marked invalid.
				expect(
					pathInput("Columns", 1)
						.element()
						.getAttribute("aria-invalid"),
				).not.toBe("true");

				// Other changes made while a path is invalid send nothing.
				await unitSelect().selectOptions("document");
				await expect.element(unitSelect()).toHaveValue("document");
				await settle();
				expect(coocRequests.length).toBe(before);

				await pathInput("Rows", 1).fill("ALL.Entity");
				await expect
					.poll(() => rowNodesOf(lastRequest()))
					.toEqual(["ALL.Entity"]);
				expect(colNodesOf(lastRequest())).toEqual(["ALL.Event"]);
				expect(param(lastRequest(), "unit")).toBe("document");
				expect(page.getByRole("alert").elements()).toHaveLength(0);
				expect(
					coocRequests
						.slice(before)
						.flatMap((r) => rowNodesOf(r))
						.includes(bad),
				).toBe(false);
			},
		);

		it("shows the inline node message for an invalid column path", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			const before = coocRequests.length;
			await specificNodes("Columns").click();
			await pathInput("Columns", 1).fill("a..b");
			await expect
				.element(page.getByRole("alert"))
				.toHaveTextContent(NODE_MESSAGE);
			await expect
				.element(pathInput("Columns", 1))
				.toHaveAccessibleDescription(NODE_MESSAGE);
			await settle();
			expect(coocRequests.length).toBe(before);
		});

		it("disables each axis's remove button while it has one path, and its add button at 50 paths", async () => {
			await renderExplorer();
			await specificNodes("Rows").click();
			await specificNodes("Columns").click();
			await expect.element(removePath("Rows", 1)).toBeDisabled();
			await expect.element(removePath("Columns", 1)).toBeDisabled();
			for (let n = 2; n <= 50; n += 1) {
				await addPath("Rows").click();
			}
			await expect.element(pathInput("Rows", 50)).toBeVisible();
			await expect.element(addPath("Rows")).toBeDisabled();
			await expect.element(removePath("Rows", 1)).toBeEnabled();
			// The other axis is unaffected.
			await expect.element(addPath("Columns")).toBeEnabled();
			await expect.element(removePath("Columns", 1)).toBeDisabled();
			expect(
				page.getByLabelText("Columns node path 2", exact).elements(),
			).toHaveLength(0);
		});

		it("shows no Key select on an axis using Ontology nodes", async () => {
			await renderExplorer();
			await expect.element(categorySelect("Rows")).toBeVisible();
			expect(keySelect("Rows").elements()).toHaveLength(0);
			expect(keySelect("Columns").elements()).toHaveLength(0);
		});

		it("lists each axis's own sorted metadata names after an empty placeholder", async () => {
			await renderExplorer();
			await categorySelect("Rows").selectOptions("annotation_metadata");
			await categorySelect("Columns").selectOptions("document_metadata");
			await waitForKey("Rows", "sentiment");
			await waitForKey("Columns", "author");
			const rows = selectOptions(keySelect("Rows"));
			const columns = selectOptions(keySelect("Columns"));
			expect(rows[0]!.value).toBe("");
			expect(columns[0]!.value).toBe("");
			expect(rows.slice(1).map((o) => o.value)).toEqual([
				"confidence",
				"sentiment",
			]);
			expect(columns.slice(1).map((o) => o.value)).toEqual([
				"author",
				"genre",
				"year",
			]);
			await expect.element(keySelect("Rows")).toHaveValue("");
			await expect.element(keySelect("Columns")).toHaveValue("");
			expect(metadataRequests).toBeGreaterThanOrEqual(1);
		});

		it("hides the node choice for an axis using metadata, and keeps it on the other", async () => {
			await renderExplorer();
			await categorySelect("Rows").selectOptions("sentence_metadata");
			await waitForKey("Rows", "polarity");
			expect(allNodes("Rows").elements()).toHaveLength(0);
			expect(specificNodes("Rows").elements()).toHaveLength(0);
			await expect.element(allNodes("Columns")).toBeVisible();
		});

		it.each([
			["Rows", "sentence_metadata", "polarity", "row_key"],
			["Columns", "annotation_metadata", "confidence", "col_key"],
		] as const)(
			"sends no request with %s on %s until a key is chosen",
			async (axis, category, key, name) => {
				const { container } = await renderExplorer();
				await waitForHeatmap(container);
				const before = coocRequests.length;
				await categorySelect(axis).selectOptions(category);
				await waitForKey(axis, key);
				await settle();
				expect(coocRequests.length).toBe(before);

				await keySelect(axis).selectOptions(key);
				await expect
					.poll(() => coocRequests.length)
					.toBeGreaterThan(before);
				expect(param(lastRequest(), name)).toBe(key);
				expect(
					coocRequests
						.slice(before)
						.every((r) => param(r, name) === key),
				).toBe(true);
			},
		);

		it("clears only the changed axis's key when its category changes", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await chooseKey("Rows", "annotation_metadata", "sentiment");
			await chooseKey("Columns", "document_metadata", "year");
			const before = coocRequests.length;

			await categorySelect("Columns").selectOptions("sentence_metadata");
			await waitForKey("Columns", "polarity");
			await expect.element(keySelect("Columns")).toHaveValue("");
			await expect.element(keySelect("Rows")).toHaveValue("sentiment");
			await settle();
			expect(coocRequests.length).toBe(before);

			await keySelect("Columns").selectOptions("length");
			await expect
				.poll(() => param(lastRequest(), "col_key"))
				.toBe("length");
			expect(param(lastRequest(), "row_key")).toBe("sentiment");
		});

		it("sends no key for an axis switched back to Ontology nodes", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await chooseKey("Rows", "annotation_metadata", "sentiment");
			await categorySelect("Rows").selectOptions("node");
			await expect
				.poll(() => param(lastRequest(), "row_category"))
				.toBe("node");
			expect(lastRequest().searchParams.has("row_key")).toBe(false);
		});
	});

	describe("shared unit (criterion 2)", () => {
		it("has exactly one Unit select with Mentions, Sentences and Documents", async () => {
			await renderExplorer();
			await expect.element(unitSelect()).toBeVisible();
			expect(unitSelect().elements()).toHaveLength(1);
			expect(
				selectOptions(unitSelect()).map(({ value, text }) => ({
					value,
					text,
				})),
			).toEqual([
				{ value: "mention", text: "Mentions" },
				{ value: "sentence", text: "Sentences" },
				{ value: "document", text: "Documents" },
			]);
		});

		it.each([
			["node", "node", ["mention", "sentence", "document"]],
			[
				"annotation_metadata",
				"node",
				["mention", "sentence", "document"],
			],
			["node", "sentence_metadata", ["sentence", "document"]],
			["sentence_metadata", "node", ["sentence", "document"]],
			[
				"sentence_metadata",
				"annotation_metadata",
				["sentence", "document"],
			],
			["node", "document_metadata", ["document"]],
			["document_metadata", "node", ["document"]],
			["sentence_metadata", "document_metadata", ["document"]],
			["topic", "node", ["sentence", "document"]],
			["node", "topic", ["sentence", "document"]],
			["topic", "topic", ["sentence", "document"]],
			["topic", "annotation_metadata", ["sentence", "document"]],
			["sentence_metadata", "topic", ["sentence", "document"]],
			["topic", "document_metadata", ["document"]],
			["document_metadata", "topic", ["document"]],
		] as const)(
			"enables only the units both %s rows and %s columns allow",
			async (rows, columns, allowed) => {
				await renderExplorer();
				await categorySelect("Rows").selectOptions(rows);
				await categorySelect("Columns").selectOptions(columns);
				await expect.element(categorySelect("Rows")).toHaveValue(rows);
				await expect
					.element(categorySelect("Columns"))
					.toHaveValue(columns);
				await expect.poll(enabledUnits).toEqual([...allowed]);
				// Every unit stays listed; disallowed ones are disabled, not removed.
				expect(selectOptions(unitSelect())).toHaveLength(3);
			},
		);

		it("falls back to the finest shared unit as each axis narrows the units", async () => {
			await renderExplorer();
			await expect.element(unitSelect()).toHaveValue("mention");
			await categorySelect("Columns").selectOptions("sentence_metadata");
			await expect.element(unitSelect()).toHaveValue("sentence");
			await categorySelect("Rows").selectOptions("document_metadata");
			await expect.element(unitSelect()).toHaveValue("document");
		});

		it("falls back from Mentions straight to Documents when a row axis allows only documents", async () => {
			await renderExplorer();
			await categorySelect("Rows").selectOptions("document_metadata");
			await expect.element(unitSelect()).toHaveValue("document");
		});

		it("keeps a unit both categories still allow", async () => {
			await renderExplorer();
			await unitSelect().selectOptions("sentence");
			await categorySelect("Rows").selectOptions("sentence_metadata");
			await expect.element(unitSelect()).toHaveValue("sentence");
			await categorySelect("Columns").selectOptions(
				"annotation_metadata",
			);
			await expect.element(unitSelect()).toHaveValue("sentence");
		});

		it("does not switch back to a finer unit when the categories widen again", async () => {
			await renderExplorer();
			await categorySelect("Columns").selectOptions("document_metadata");
			await expect.element(unitSelect()).toHaveValue("document");
			await categorySelect("Columns").selectOptions("node");
			await expect
				.poll(enabledUnits)
				.toEqual(["mention", "sentence", "document"]);
			await expect.element(unitSelect()).toHaveValue("document");
		});

		it("sends the chosen unit", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await unitSelect().selectOptions("sentence");
			await expect
				.poll(() => param(lastRequest(), "unit"))
				.toBe("sentence");
		});

		it("sends the fallback unit with the new category", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await chooseKey("Rows", "sentence_metadata", "length");
			expect(param(lastRequest(), "unit")).toBe("sentence");
			expect(
				coocRequests.some(
					(r) =>
						param(r, "row_category") === "sentence_metadata" &&
						param(r, "unit") === "mention",
				),
			).toBe(false);
		});
	});

	describe("minimum count (criterion 2)", () => {
		it.each(["2", "10", "1000000"])(
			"sends a minimum count of %s",
			async (value) => {
				const { container } = await renderExplorer();
				await waitForHeatmap(container);
				await minCountInput().fill(value);
				await expect
					.poll(() => param(lastRequest(), "min_count"))
					.toBe(value);
			},
		);

		it.each(["0", "-1", "1.5", "1e3", "abc", "", " "])(
			"shows the inline message for %j and sends nothing until it is fixed",
			async (bad) => {
				const { container } = await renderExplorer();
				await waitForHeatmap(container);
				const before = coocRequests.length;

				await minCountInput().fill(bad);
				const alert = page.getByRole("alert");
				await expect
					.element(alert)
					.toHaveTextContent(MIN_COUNT_MESSAGE);
				await expect
					.element(minCountInput())
					.toHaveAttribute("aria-invalid", "true");
				const describedBy = minCountInput()
					.element()
					.getAttribute("aria-describedby");
				expect(describedBy).toBeTruthy();
				expect(alert.element().id).toBe(describedBy);
				await settle();
				expect(coocRequests.length).toBe(before);

				await unitSelect().selectOptions("document");
				await settle();
				expect(coocRequests.length).toBe(before);

				await minCountInput().fill("3");
				await expect
					.poll(() => param(lastRequest(), "min_count"))
					.toBe("3");
				expect(param(lastRequest(), "unit")).toBe("document");
				expect(page.getByRole("alert").elements()).toHaveLength(0);
				expect(
					minCountInput().element().getAttribute("aria-invalid"),
				).not.toBe("true");
			},
		);
	});

	describe("heatmap (criterion 3)", () => {
		it("draws the rows down the side and the columns across the top by label, with 0 for missing cells", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			expect(columnHeaders(container)).toEqual(["Place", "Meeting"]);
			expect(grid(container)).toEqual([
				["Person", "12", "0"],
				["Organization", "0", "4"],
			]);
		});

		it("draws different categories on each axis", async () => {
			responder = (url) =>
				param(url, "col_key")
					? json(
							cooc(
								DEFAULT_ROWS,
								[
									{
										item: "reuters",
										label: "Reuters",
										count: 9,
									},
									{ item: "ap", label: "AP", count: 2 },
								],
								[
									{
										row: "ALL.Entity.Org",
										column: "ap",
										count: 2,
									},
								],
							),
						)
					: defaultResponder();
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await chooseKey("Columns", "document_metadata", "author");
			await expect
				.poll(() => columnHeaders(container))
				.toEqual(["Reuters", "AP"]);
			expect(grid(container)).toEqual([
				["Person", "0", "0"],
				["Organization", "0", "2"],
			]);
		});

		it("renders labels as text, never as HTML", async () => {
			const label = `<img src=x onerror="window.__xss=1">`;
			const column = `<b id="injected">bold</b>`;
			responder = () =>
				json(
					cooc(
						[{ item: "r", label, count: 1 }],
						[{ item: "c", label: column, count: 1 }],
						[{ row: "r", column: "c", count: 1 }],
					),
				);
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			expect(grid(container)).toEqual([[label, "1"]]);
			expect(columnHeaders(container)).toEqual([column]);
			expect(container.querySelector("img")).toBeNull();
			expect(container.querySelector("#injected")).toBeNull();
		});
	});

	describe("paging each axis (criterion 4)", () => {
		beforeEach(() => {
			responder = pagedResponder;
		});

		it("shows Rows 1 of 3 and Columns 1 of 4 with Previous disabled and Next enabled", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await expect.element(rowsPager(1, 3)).toBeVisible();
			await expect.element(columnsPager(1, 4)).toBeVisible();
			await expect.element(previousRows()).toBeDisabled();
			await expect.element(nextRows()).toBeEnabled();
			await expect.element(previousColumns()).toBeDisabled();
			await expect.element(nextColumns()).toBeEnabled();
		});

		it("Next rows changes only row_cursor", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await nextRows().click();
			await expect.poll(() => rowCursorOf(lastRequest())).toBe("2");
			expect(colCursorOf(lastRequest())).toBe("1");
			await expect.element(rowsPager(2, 3)).toBeVisible();
			await expect.element(columnsPager(1, 4)).toBeVisible();
			await expect.poll(() => grid(container)).toEqual([["Row 2", "21"]]);
			expect(columnHeaders(container)).toEqual(["Col 1"]);
			await expect.element(previousRows()).toBeEnabled();
			await expect.element(previousColumns()).toBeDisabled();
		});

		it("Next columns changes only col_cursor", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await nextRows().click();
			await expect.element(rowsPager(2, 3)).toBeVisible();

			await nextColumns().click();
			await expect.poll(() => colCursorOf(lastRequest())).toBe("2");
			expect(rowCursorOf(lastRequest())).toBe("2");
			await expect.element(columnsPager(2, 4)).toBeVisible();
			await expect.element(rowsPager(2, 3)).toBeVisible();
			await expect
				.poll(() => columnHeaders(container))
				.toEqual(["Col 2"]);
			expect(grid(container)).toEqual([["Row 2", "22"]]);
		});

		it("pages each axis to its end and back independently", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);

			await nextRows().click();
			await expect.element(rowsPager(2, 3)).toBeVisible();
			await nextRows().click();
			await expect.element(rowsPager(3, 3)).toBeVisible();
			await expect.element(nextRows()).toBeDisabled();
			await expect.element(nextColumns()).toBeEnabled();

			for (const n of [2, 3, 4]) {
				await nextColumns().click();
				await expect.element(columnsPager(n, 4)).toBeVisible();
				expect(rowCursorOf(lastRequest())).toBe("3");
			}
			await expect.element(nextColumns()).toBeDisabled();
			await expect.element(rowsPager(3, 3)).toBeVisible();
			await expect.poll(() => grid(container)).toEqual([["Row 3", "34"]]);

			await previousRows().click();
			await expect.element(rowsPager(2, 3)).toBeVisible();
			await expect.element(columnsPager(4, 4)).toBeVisible();
			await expect.poll(() => grid(container)).toEqual([["Row 2", "24"]]);

			await previousColumns().click();
			await expect.element(columnsPager(3, 4)).toBeVisible();
			await expect.element(rowsPager(2, 3)).toBeVisible();
			await expect.poll(() => grid(container)).toEqual([["Row 2", "23"]]);
		});

		it("keeps the categories, nodes, unit and minimum count while paging", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await unitSelect().selectOptions("sentence");
			await minCountInput().fill("2");
			await specificNodes("Rows").click();
			await pathInput("Rows", 1).fill("ALL");
			await expect.poll(() => rowNodesOf(lastRequest())).toEqual(["ALL"]);
			await expect.element(rowsPager(1, 3)).toBeVisible();

			await nextRows().click();
			await expect.poll(() => rowCursorOf(lastRequest())).toBe("2");
			await nextColumns().click();
			await expect.poll(() => colCursorOf(lastRequest())).toBe("2");
			const sent = lastRequest();
			expect(param(sent, "unit")).toBe("sentence");
			expect(param(sent, "min_count")).toBe("2");
			expect(rowNodesOf(sent)).toEqual(["ALL"]);
			expect(param(sent, "row_category")).toBe("node");
			expect(param(sent, "col_category")).toBe("node");
		});

		it("sends the server's row and column cursors, not the cursor plus or minus one", async () => {
			// Rows: 1 -> next 4, 4 -> previous 2. Columns: 1 -> next 3, 3 -> previous 2.
			const rowLinks: Record<number, [number | null, number | null]> = {
				1: [null, 4],
				2: [1, 4],
				4: [2, null],
			};
			const colLinks: Record<number, [number | null, number | null]> = {
				1: [null, 3],
				2: [1, 3],
				3: [2, null],
			};
			responder = (url) => {
				const rc = Number(rowCursorOf(url));
				const cc = Number(colCursorOf(url));
				const [rp, rn] = rowLinks[rc] ?? [null, null];
				const [cp, cn] = colLinks[cc] ?? [null, null];
				return json(
					cooc(
						[{ item: `row-${rc}`, label: `Row ${rc}`, count: rc }],
						[{ item: `col-${cc}`, label: `Col ${cc}`, count: cc }],
						[],
						{
							total: 9,
							total_pages: 9,
							previous_cursor: rp,
							next_cursor: rn,
						},
						{
							total: 7,
							total_pages: 7,
							previous_cursor: cp,
							next_cursor: cn,
						},
					),
				);
			};
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await expect.element(rowsPager(1, 9)).toBeVisible();
			await expect.element(columnsPager(1, 7)).toBeVisible();

			await nextRows().click();
			await expect.poll(() => rowCursorOf(lastRequest())).toBe("4");
			await expect.element(rowsPager(4, 9)).toBeVisible();
			await previousRows().click();
			await expect.poll(() => rowCursorOf(lastRequest())).toBe("2");
			await expect.element(rowsPager(2, 9)).toBeVisible();

			await nextColumns().click();
			await expect.poll(() => colCursorOf(lastRequest())).toBe("3");
			await expect.element(columnsPager(3, 7)).toBeVisible();
			await previousColumns().click();
			await expect.poll(() => colCursorOf(lastRequest())).toBe("2");
			await expect.element(columnsPager(2, 7)).toBeVisible();

			expect(
				coocRequests.every((r) =>
					["1", "2", "4"].includes(rowCursorOf(r)),
				),
			).toBe(true);
			expect(
				coocRequests.every((r) =>
					["1", "2", "3"].includes(colCursorOf(r)),
				),
			).toBe(true);
		});

		async function goToPage2Both(container: HTMLElement) {
			await waitForHeatmap(container);
			await nextRows().click();
			await expect.element(rowsPager(2, 3)).toBeVisible();
			await nextColumns().click();
			await expect.element(columnsPager(2, 4)).toBeVisible();
			expect(rowCursorOf(lastRequest())).toBe("2");
			expect(colCursorOf(lastRequest())).toBe("2");
		}

		async function expectFirstPages() {
			await expect.element(rowsPager(1, 3)).toBeVisible();
			await expect.element(columnsPager(1, 4)).toBeVisible();
			expect(param(lastRequest(), "row_cursor")).toBe("1");
			expect(param(lastRequest(), "col_cursor")).toBe("1");
		}

		it.each([
			[
				"the unit",
				async () => {
					await unitSelect().selectOptions("document");
					await expect
						.poll(() => param(lastRequest(), "unit"))
						.toBe("document");
				},
			],
			[
				"the minimum count",
				async () => {
					await minCountInput().fill("3");
					await expect
						.poll(() => param(lastRequest(), "min_count"))
						.toBe("3");
				},
			],
			[
				"the rows category and key",
				async () => {
					await chooseKey("Rows", "annotation_metadata", "sentiment");
				},
			],
			[
				"the columns category and key",
				async () => {
					await chooseKey("Columns", "document_metadata", "author");
				},
			],
			[
				"the rows node mode and paths",
				async () => {
					await specificNodes("Rows").click();
					await pathInput("Rows", 1).fill("ALL");
					await expect
						.poll(() => rowNodesOf(lastRequest()))
						.toEqual(["ALL"]);
				},
			],
			[
				"the columns node mode and paths",
				async () => {
					await specificNodes("Columns").click();
					await pathInput("Columns", 1).fill("ALL");
					await expect
						.poll(() => colNodesOf(lastRequest()))
						.toEqual(["ALL"]);
				},
			],
		] as const)(
			"returns both axes to the first page when %s change",
			async (_name, change) => {
				const { container } = await renderExplorer();
				await goToPage2Both(container);
				await change();
				await expectFirstPages();
			},
		);

		it("returns both axes to the first page when a key changes on its axis", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await chooseKey("Columns", "annotation_metadata", "sentiment");
			await goToPage2Both(container);
			await keySelect("Columns").selectOptions("confidence");
			await expect
				.poll(() => param(lastRequest(), "col_key"))
				.toBe("confidence");
			await expectFirstPages();
		});

		it("returns both axes to the first page when a node path changes or is removed", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await specificNodes("Rows").click();
			await pathInput("Rows", 1).fill("ALL.Entity");
			await addPath("Rows").click();
			await pathInput("Rows", 2).fill("ALL.Event");
			await expect
				.poll(() => rowNodesOf(lastRequest()))
				.toEqual(["ALL.Entity", "ALL.Event"]);
			await goToPage2Both(container);

			await pathInput("Rows", 2).fill("ALL.Topic");
			await expect
				.poll(() => rowNodesOf(lastRequest()))
				.toEqual(["ALL.Entity", "ALL.Topic"]);
			await expectFirstPages();

			await nextRows().click();
			await expect.element(rowsPager(2, 3)).toBeVisible();
			await nextColumns().click();
			await expect.element(columnsPager(2, 4)).toBeVisible();
			await removePath("Rows", 1).click();
			await expect
				.poll(() => rowNodesOf(lastRequest()))
				.toEqual(["ALL.Topic"]);
			await expectFirstPages();
		});

		it("returns both axes to the first page when an axis goes back to All nodes", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await specificNodes("Columns").click();
			await pathInput("Columns", 1).fill("ALL");
			await expect.poll(() => colNodesOf(lastRequest())).toEqual(["ALL"]);
			await goToPage2Both(container);
			await allNodes("Columns").click();
			await expect
				.poll(() => lastRequest().searchParams.has("col_nodes"))
				.toBe(false);
			await expectFirstPages();
		});
	});

	describe("loading, empty and error states (criterion 5)", () => {
		it("shows a spinner while the request is pending", async () => {
			responder = () => new Promise<Response>(() => {});
			await renderExplorer();
			await waitForFirstRequest();
			await expect
				.element(page.getByRole("status", { name: "Loading" }))
				.toBeVisible();
		});

		it.each([
			["rows", () => json(cooc([], DEFAULT_COLUMNS, []))],
			["columns", () => json(cooc(DEFAULT_ROWS, [], []))],
			["both axes", () => json(cooc([], [], []))],
		] as const)(
			"shows No results. and no heatmap when %s are empty",
			async (_name, empty) => {
				responder = empty;
				const { container } = await renderExplorer();
				await expect.element(page.getByText(EMPTY_TEXT)).toBeVisible();
				expect(heatmapTable(container)).toBeUndefined();
				expect(grid(container)).toEqual([]);
			},
		);

		it("shows the heatmap, not No results., when both axes have items but there are no cells", async () => {
			responder = () => json(cooc(DEFAULT_ROWS, DEFAULT_COLUMNS, []));
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			expect(grid(container)).toEqual([
				["Person", "0", "0"],
				["Organization", "0", "0"],
			]);
			expect(document.body.textContent).not.toContain(EMPTY_TEXT);
		});

		it("shows the not-found message for a 404 on a row node path", async () => {
			responder = (url) =>
				rowNodesOf(url).length
					? json({ detail: SECRET, code: 404 }, 404)
					: defaultResponder();
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await specificNodes("Rows").click();
			await pathInput("Rows", 1).fill("ALL.Nope");
			await expect.element(page.getByText(NOT_FOUND_TEXT)).toBeVisible();
			await expect.element(page.getByRole("alert")).toBeVisible();
			expect(document.body.textContent).not.toMatch(
				/Failed to load (annotation )?co-occurrence/,
			);
			expect(document.body.textContent).not.toContain(SECRET);
		});

		it("shows the not-found message for a 404 on a column metadata key", async () => {
			responder = (url) =>
				param(url, "col_key")
					? json({ detail: SECRET, code: 404 }, 404)
					: defaultResponder();
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await categorySelect("Columns").selectOptions("document_metadata");
			await waitForKey("Columns", "year");
			await keySelect("Columns").selectOptions("year");
			await expect.element(page.getByText(NOT_FOUND_TEXT)).toBeVisible();
			expect(document.body.textContent).not.toContain(SECRET);
		});

		it("shows the generic error, not the body, for a 500", async () => {
			responder = () =>
				json({ detail: SECRET, reason: SECRET, code: 500 }, 500);
			await renderExplorer();
			await waitForFirstRequest();
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			await expect
				.element(page.getByRole("alert"))
				.toHaveTextContent(ERROR_TEXT);
			expect(document.body.textContent).not.toContain(NOT_FOUND_TEXT);
			expect(document.body.textContent).not.toContain(SECRET);
		});

		it("shows the generic error for a plain-text 502", async () => {
			responder = () =>
				new Response(`Bad gateway ${SECRET}`, {
					status: 502,
					headers: { "Content-Type": "text/plain" },
				});
			await renderExplorer();
			await waitForFirstRequest();
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			expect(document.body.textContent).not.toContain(SECRET);
			expect(document.body.textContent).not.toContain(NOT_FOUND_TEXT);
		});

		it("shows the generic error for a network failure", async () => {
			responder = () => {
				throw new TypeError(`Failed to fetch ${SECRET}`);
			};
			await renderExplorer();
			await waitForFirstRequest();
			await expect.element(page.getByText(ERROR_TEXT)).toBeVisible();
			expect(document.body.textContent).not.toContain(SECRET);
			expect(document.body.textContent).not.toContain(NOT_FOUND_TEXT);
		});
	});
	describe("topics (story 084)", () => {
		const TOPIC_ROWS: Item[] = [
			{ item: "topic-7f3a91", label: "Sports", count: 9 },
			{ item: "topic-0b22c4", label: "Elections", count: 4 },
		];
		const TOPIC_COLUMNS: Item[] = [
			{ item: "topic-55aa01", label: "Weather", count: 6 },
			{ item: "topic-91cc3e", label: "Markets", count: 3 },
		];
		const TOPIC_IDS = [...TOPIC_ROWS, ...TOPIC_COLUMNS].map((t) => t.item);

		/** Topic axes get topic items; other axes get the default items. */
		function topicResponder(url: URL): Response {
			const rowTopic = param(url, "row_category") === "topic";
			const colTopic = param(url, "col_category") === "topic";
			const rows = rowTopic ? TOPIC_ROWS : DEFAULT_ROWS;
			const columns = colTopic ? TOPIC_COLUMNS : DEFAULT_COLUMNS;
			return json(
				cooc(rows, columns, [
					{ row: rows[0]!.item, column: columns[0]!.item, count: 7 },
					{ row: rows[1]!.item, column: columns[1]!.item, count: 2 },
				]),
			);
		}

		beforeEach(() => {
			responder = topicResponder;
		});

		const AXES = [
			{
				axis: "Rows",
				other: "Columns",
				prefix: "row",
				otherPrefix: "col",
			},
			{
				axis: "Columns",
				other: "Rows",
				prefix: "col",
				otherPrefix: "row",
			},
		] as const;

		const topicRequests = (prefix: "row" | "col") =>
			coocRequests.filter(
				(r) => param(r, `${prefix}_category`) === "topic",
			);

		function expectTopicAxis(url: URL, prefix: "row" | "col") {
			expect(param(url, `${prefix}_category`)).toBe("topic");
			expect(url.searchParams.has(`${prefix}_key`)).toBe(false);
			expect(url.searchParams.has(`${prefix}_nodes`)).toBe(false);
		}

		describe.each(AXES)(
			"Topics on $axis",
			({ axis, other, prefix, otherPrefix }) => {
				it("sends the topic category with no key and no nodes (criterion 1)", async () => {
					const { container } = await renderExplorer();
					await waitForHeatmap(container);
					await categorySelect(axis).selectOptions("topic");
					await expect
						.element(categorySelect(axis))
						.toHaveValue("topic");
					await expect
						.poll(() => topicRequests(prefix).length)
						.toBeGreaterThan(0);
					for (const url of topicRequests(prefix)) {
						expectTopicAxis(url, prefix);
						expect(param(url, `${otherPrefix}_category`)).toBe(
							"node",
						);
						expect(param(url, "row_cursor")).toBe("1");
						expect(param(url, "col_cursor")).toBe("1");
					}
					expectOnlyAllowedParams();
				});

				it("sends no nodes after Specific nodes with a path were chosen on that axis (criterion 1)", async () => {
					const { container } = await renderExplorer();
					await waitForHeatmap(container);
					await specificNodes(axis).click();
					await pathInput(axis, 1).fill("ALL.Entity");
					await expect
						.poll(() =>
							lastRequest().searchParams.getAll(
								`${prefix}_nodes`,
							),
						)
						.toEqual(["ALL.Entity"]);
					await categorySelect(axis).selectOptions("topic");
					await expect
						.poll(() => topicRequests(prefix).length)
						.toBeGreaterThan(0);
					for (const url of topicRequests(prefix)) {
						expectTopicAxis(url, prefix);
					}
				});

				it("sends no nodes after an invalid path was entered on that axis (criterion 1)", async () => {
					const { container } = await renderExplorer();
					await waitForHeatmap(container);
					await specificNodes(axis).click();
					await pathInput(axis, 1).fill("not a path!");
					await expect
						.element(page.getByText(NODE_MESSAGE))
						.toBeVisible();
					await categorySelect(axis).selectOptions("topic");
					await expect
						.poll(() => topicRequests(prefix).length)
						.toBeGreaterThan(0);
					for (const url of topicRequests(prefix)) {
						expectTopicAxis(url, prefix);
					}
					expect(
						page.getByText(NODE_MESSAGE).elements(),
					).toHaveLength(0);
				});

				it("sends no key after a metadata key was chosen on that axis (criterion 1)", async () => {
					const { container } = await renderExplorer();
					await waitForHeatmap(container);
					await chooseKey(axis, "annotation_metadata", "sentiment");
					await categorySelect(axis).selectOptions("topic");
					await expect
						.poll(() => topicRequests(prefix).length)
						.toBeGreaterThan(0);
					for (const url of topicRequests(prefix)) {
						expectTopicAxis(url, prefix);
					}
				});

				it("keeps the other axis's metadata key (criterion 1)", async () => {
					const { container } = await renderExplorer();
					await waitForHeatmap(container);
					await chooseKey(other, "annotation_metadata", "sentiment");
					await categorySelect(axis).selectOptions("topic");
					await expect
						.poll(() => topicRequests(prefix).length)
						.toBeGreaterThan(0);
					const sent = lastRequest();
					expectTopicAxis(sent, prefix);
					expect(param(sent, `${otherPrefix}_category`)).toBe(
						"annotation_metadata",
					);
					expect(param(sent, `${otherPrefix}_key`)).toBe("sentiment");
				});

				it("hides that axis's Key select and node controls, and keeps the other axis's (criterion 2)", async () => {
					const { container } = await renderExplorer();
					await waitForHeatmap(container);
					await specificNodes(axis).click();
					await expect.element(pathInput(axis, 1)).toBeVisible();
					await categorySelect(axis).selectOptions("topic");
					await expect
						.poll(() => allNodes(axis).elements())
						.toHaveLength(0);
					expect(specificNodes(axis).elements()).toHaveLength(0);
					expect(pathInput(axis, 1).elements()).toHaveLength(0);
					expect(addPath(axis).elements()).toHaveLength(0);
					expect(removePath(axis, 1).elements()).toHaveLength(0);
					expect(keySelect(axis).elements()).toHaveLength(0);
					expect(
						page.getByText(`${axis} nodes`, exact).elements(),
					).toHaveLength(0);
					await expect.element(allNodes(other)).toBeVisible();
					await expect.element(specificNodes(other)).toBeVisible();
				});

				it("disables Mentions and falls back to Sentences in the request (criterion 2)", async () => {
					const { container } = await renderExplorer();
					await waitForHeatmap(container);
					await expect.element(unitSelect()).toHaveValue("mention");
					await categorySelect(axis).selectOptions("topic");
					await expect.element(unitSelect()).toHaveValue("sentence");
					await expect
						.poll(enabledUnits)
						.toEqual(["sentence", "document"]);
					await expect
						.poll(() => topicRequests(prefix).length)
						.toBeGreaterThan(0);
					for (const url of topicRequests(prefix)) {
						expect(param(url, "unit")).toBe("sentence");
					}
				});

				it("lets Documents be chosen and sends it (criterion 2)", async () => {
					const { container } = await renderExplorer();
					await waitForHeatmap(container);
					await categorySelect(axis).selectOptions("topic");
					await expect.element(unitSelect()).toHaveValue("sentence");
					await unitSelect().selectOptions("document");
					await expect
						.poll(() => param(lastRequest(), "unit"))
						.toBe("document");
					expectTopicAxis(lastRequest(), prefix);
				});

				it("with Document metadata on the other axis leaves only Documents and sends unit=document (criterion 3)", async () => {
					const { container } = await renderExplorer();
					await waitForHeatmap(container);
					await categorySelect(axis).selectOptions("topic");
					await expect.element(unitSelect()).toHaveValue("sentence");
					await chooseKey(other, "document_metadata", "author");
					await expect.element(unitSelect()).toHaveValue("document");
					await expect.poll(enabledUnits).toEqual(["document"]);
					const sent = lastRequest();
					expectTopicAxis(sent, prefix);
					expect(param(sent, `${otherPrefix}_category`)).toBe(
						"document_metadata",
					);
					expect(param(sent, `${otherPrefix}_key`)).toBe("author");
					expect(param(sent, "unit")).toBe("document");
				});

				it("chosen after Document metadata on the other axis keeps only Documents (criterion 3)", async () => {
					const { container } = await renderExplorer();
					await waitForHeatmap(container);
					await chooseKey(other, "document_metadata", "author");
					await expect.element(unitSelect()).toHaveValue("document");
					await categorySelect(axis).selectOptions("topic");
					await expect
						.poll(() => topicRequests(prefix).length)
						.toBeGreaterThan(0);
					await expect.poll(enabledUnits).toEqual(["document"]);
					await expect.element(unitSelect()).toHaveValue("document");
					for (const url of topicRequests(prefix)) {
						expect(param(url, "unit")).toBe("document");
					}
				});
			},
		);

		it("sends topic on both axes with no keys and no nodes (criterion 1)", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await categorySelect("Rows").selectOptions("topic");
			await categorySelect("Columns").selectOptions("topic");
			await expect
				.poll(
					() =>
						coocRequests.filter(
							(r) =>
								param(r, "row_category") === "topic" &&
								param(r, "col_category") === "topic",
						).length,
				)
				.toBeGreaterThan(0);
			const sent = lastRequest();
			expectTopicAxis(sent, "row");
			expectTopicAxis(sent, "col");
			expect(param(sent, "unit")).toBe("sentence");
			expect(page.getByRole("radio").elements()).toHaveLength(0);
		});

		it("draws topic labels, never topic ids, in the row and column headers (criterion 4)", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await categorySelect("Rows").selectOptions("topic");
			await categorySelect("Columns").selectOptions("topic");
			await expect
				.poll(() => columnHeaders(container))
				.toEqual(["Weather", "Markets"]);
			expect(grid(container)).toEqual([
				["Sports", "7", "0"],
				["Elections", "0", "2"],
			]);
			const body = container.textContent ?? "";
			for (const id of TOPIC_IDS) {
				expect(body).not.toContain(id);
			}
		});

		it("renders HTML-looking topic labels as text (criterion 4)", async () => {
			const rowLabel = `<b id="injected-row">Sports</b>`;
			const colLabel = `<i id="injected-col">Weather</i>`;
			responder = (url) =>
				param(url, "row_category") === "topic"
					? json(
							cooc(
								[
									{
										item: "topic-1",
										label: rowLabel,
										count: 1,
									},
								],
								[
									{
										item: "topic-2",
										label: colLabel,
										count: 1,
									},
								],
								[
									{
										row: "topic-1",
										column: "topic-2",
										count: 1,
									},
								],
							),
						)
					: defaultResponder();
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await categorySelect("Rows").selectOptions("topic");
			await expect.poll(() => grid(container)).toEqual([[rowLabel, "1"]]);
			expect(columnHeaders(container)).toEqual([colLabel]);
			expect(container.querySelector("#injected-row")).toBeNull();
			expect(container.querySelector("#injected-col")).toBeNull();
			expect(container.querySelector("b")).toBeNull();
			expect(container.querySelector("i")).toBeNull();
		});
	});
});

// Story 085-analytics-node-paths-include-descendants:
//   criterion 6: each axis with Specific nodes shows the hint "Each path includes the nodes below it." under its
//                own node path inputs (inside its "Rows" / "Columns" group, after its last path input). It is plain
//                text (not an alert) and is not shown for an axis with All nodes, a metadata category or Topics.
describe("node path hint (story 085, criterion 6)", () => {
	const HINT = "Each path includes the nodes below it.";
	const AXES = [
		{ axis: "Rows", other: "Columns" },
		{ axis: "Columns", other: "Rows" },
	] as const;
	const hintIn = (axis: Axis) =>
		axisGroup(axis).getByText(HINT, { exact: true });
	const allHints = () => page.getByText(HINT, { exact: true });

	/** True when `after` comes after `before` in document order. */
	function follows(before: Element, after: Element): boolean {
		return Boolean(
			before.compareDocumentPosition(after) &
			Node.DOCUMENT_POSITION_FOLLOWING,
		);
	}

	it("shows no hint while both axes use All nodes", async () => {
		const { container } = await renderExplorer();
		await waitForHeatmap(container);
		await expect.element(allNodes("Rows")).toBeChecked();
		await expect.element(allNodes("Columns")).toBeChecked();
		expect(allHints().elements()).toHaveLength(0);
	});

	it.each(AXES)(
		"shows the hint under the $axis path input only",
		async ({ axis, other }) => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await specificNodes(axis).click();
			await expect.element(pathInput(axis, 1)).toBeVisible();
			await expect.element(hintIn(axis)).toBeVisible();
			expect(hintIn(axis).elements()).toHaveLength(1);
			expect(hintIn(other).elements()).toHaveLength(0);
			expect(allHints().elements()).toHaveLength(1);
			expect(
				follows(pathInput(axis, 1).element(), hintIn(axis).element()),
			).toBe(true);
			expect(page.getByRole("alert").elements()).toHaveLength(0);
		},
	);

	it("shows one hint for each axis with Specific nodes", async () => {
		const { container } = await renderExplorer();
		await waitForHeatmap(container);
		await specificNodes("Rows").click();
		await specificNodes("Columns").click();
		await expect.element(hintIn("Rows")).toBeVisible();
		await expect.element(hintIn("Columns")).toBeVisible();
		expect(hintIn("Rows").elements()).toHaveLength(1);
		expect(hintIn("Columns").elements()).toHaveLength(1);
		expect(allHints().elements()).toHaveLength(2);
	});

	it.each(AXES)(
		"keeps one $axis hint after the last of several paths",
		async ({ axis }) => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await specificNodes(axis).click();
			await pathInput(axis, 1).fill("ALL.Entity");
			await addPath(axis).click();
			await expect.element(pathInput(axis, 2)).toBeVisible();
			await expect.element(hintIn(axis)).toBeVisible();
			expect(hintIn(axis).elements()).toHaveLength(1);
			expect(
				follows(pathInput(axis, 2).element(), hintIn(axis).element()),
			).toBe(true);
		},
	);

	it.each(AXES)(
		"hides the $axis hint when it goes back to All nodes",
		async ({ axis }) => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await specificNodes(axis).click();
			await expect.element(hintIn(axis)).toBeVisible();
			await allNodes(axis).click();
			await expect.element(allNodes(axis)).toBeChecked();
			await expect.poll(() => hintIn(axis).elements().length).toBe(0);
		},
	);

	it.each(AXES)(
		"hides the $axis hint for a metadata category or Topics",
		async ({ axis }) => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await specificNodes(axis).click();
			await expect.element(hintIn(axis)).toBeVisible();
			await categorySelect(axis).selectOptions("document_metadata");
			await expect.poll(() => hintIn(axis).elements().length).toBe(0);
			await categorySelect(axis).selectOptions("topic");
			await expect.poll(() => hintIn(axis).elements().length).toBe(0);
		},
	);
});

// Story 086-analytics-show-item-parts.
//   criterion 5: each axis has a native "<A> show" select ("Rows show", "Columns show") that follows its category:
//                "Node", "Node:Content", "Content" (node, node_content, content) for Ontology nodes, defaulting to
//                Node; "Key", "Value", "Key:Value" (key, value, key_value) for the metadata categories, defaulting to
//                Value; no Show select for Topics. The request sends row_show / col_show only when it differs from
//                that axis's category default. Changing an axis's category resets its Show to the default, and
//                changing either Show sends row_cursor=1 and col_cursor=1.
describe("show selects (story 086, criterion 5)", () => {
	const showSelect = (axis: Axis) =>
		page.getByLabelText(`${axis} show`, exact);
	const showParam = (axis: Axis) =>
		axis === "Rows" ? "row_show" : "col_show";
	const NODE_SHOWS = [
		{ value: "node", text: "Node", disabled: false },
		{ value: "node_content", text: "Node:Content", disabled: false },
		{ value: "content", text: "Content", disabled: false },
	];
	const METADATA_SHOWS = [
		{ value: "key", text: "Key", disabled: false },
		{ value: "value", text: "Value", disabled: false },
		{ value: "key_value", text: "Key:Value", disabled: false },
	];
	const AXES = [
		{ axis: "Rows", other: "Columns" },
		{ axis: "Columns", other: "Rows" },
	] as const;

	it("gives each axis its own Show select for Ontology nodes, with Node selected", async () => {
		const { container } = await renderExplorer();
		await waitForHeatmap(container);
		for (const axis of ["Rows", "Columns"] as const) {
			await expect.element(showSelect(axis)).toBeVisible();
			expect(showSelect(axis).elements()).toHaveLength(1);
			expect(
				axisGroup(axis)
					.getByLabelText(`${axis} show`, exact)
					.elements(),
			).toHaveLength(1);
			expect(selectOptions(showSelect(axis))).toEqual(NODE_SHOWS);
			await expect.element(showSelect(axis)).toHaveValue("node");
		}
		expect(page.getByLabelText("Show", exact).elements()).toHaveLength(0);
	});

	it("sends neither row_show nor col_show while both are the default", async () => {
		const { container } = await renderExplorer();
		await waitForHeatmap(container);
		for (const url of coocRequests) {
			expect(url.searchParams.has("row_show")).toBe(false);
			expect(url.searchParams.has("col_show")).toBe(false);
		}
	});

	it.each(AXES)(
		"sends the $axis show for Ontology nodes, and only on that axis",
		async ({ axis, other }) => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await showSelect(axis).selectOptions("content");
			await expect
				.poll(() => param(lastRequest(), showParam(axis)))
				.toBe("content");
			expect(lastRequest().searchParams.has(showParam(other))).toBe(
				false,
			);
			await showSelect(axis).selectOptions("node_content");
			await expect
				.poll(() => param(lastRequest(), showParam(axis)))
				.toBe("node_content");
			await showSelect(axis).selectOptions("node");
			await expect
				.poll(() => lastRequest().searchParams.has(showParam(axis)))
				.toBe(false);
		},
	);

	it("sends row_show and col_show together", async () => {
		const { container } = await renderExplorer();
		await waitForHeatmap(container);
		await showSelect("Rows").selectOptions("content");
		await showSelect("Columns").selectOptions("node_content");
		await expect
			.poll(() => [
				param(lastRequest(), "row_show"),
				param(lastRequest(), "col_show"),
			])
			.toEqual(["content", "node_content"]);
	});

	it.each(AXES)(
		"offers Key, Value and Key:Value for metadata on $axis, and sends the chosen show",
		async ({ axis, other }) => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await chooseKey(axis, "annotation_metadata", "sentiment");
			expect(selectOptions(showSelect(axis))).toEqual(METADATA_SHOWS);
			await expect.element(showSelect(axis)).toHaveValue("value");
			expect(lastRequest().searchParams.has(showParam(axis))).toBe(false);
			// The other axis keeps the node choices.
			expect(selectOptions(showSelect(other))).toEqual(NODE_SHOWS);

			await showSelect(axis).selectOptions("key_value");
			await expect
				.poll(() => param(lastRequest(), showParam(axis)))
				.toBe("key_value");
			await showSelect(axis).selectOptions("key");
			await expect
				.poll(() => param(lastRequest(), showParam(axis)))
				.toBe("key");
			await showSelect(axis).selectOptions("value");
			await expect
				.poll(() => lastRequest().searchParams.has(showParam(axis)))
				.toBe(false);
		},
	);

	it.each(AXES)(
		"has no $axis show for Topics, and the other axis keeps its own",
		async ({ axis, other }) => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await showSelect(axis).selectOptions("content");
			await expect
				.poll(() => param(lastRequest(), showParam(axis)))
				.toBe("content");
			await categorySelect(axis).selectOptions("topic");
			const categoryParam =
				axis === "Rows" ? "row_category" : "col_category";
			await expect
				.poll(() => param(lastRequest(), categoryParam))
				.toBe("topic");
			await expect.poll(() => showSelect(axis).elements().length).toBe(0);
			await expect.element(showSelect(other)).toBeVisible();
			expect(lastRequest().searchParams.has(showParam(axis))).toBe(false);
		},
	);

	it.each(AXES)(
		"resets the $axis show when its category changes",
		async ({ axis, other }) => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await showSelect(axis).selectOptions("content");
			await showSelect(other).selectOptions("node_content");
			await expect
				.poll(() => param(lastRequest(), showParam(axis)))
				.toBe("content");
			await chooseKey(axis, "document_metadata", "genre");
			await expect.element(showSelect(axis)).toHaveValue("value");
			expect(lastRequest().searchParams.has(showParam(axis))).toBe(false);
			// The other axis keeps its own choice.
			await expect.element(showSelect(other)).toHaveValue("node_content");
			expect(param(lastRequest(), showParam(other))).toBe("node_content");

			await showSelect(axis).selectOptions("key");
			await expect
				.poll(() => param(lastRequest(), showParam(axis)))
				.toBe("key");
			await categorySelect(axis).selectOptions("node");
			await expect.element(showSelect(axis)).toHaveValue("node");
			await expect
				.poll(() => lastRequest().searchParams.has(showParam(axis)))
				.toBe(false);
		},
	);

	async function switchToTopicsAfterContent(
		container: HTMLElement,
		axis: Axis,
	) {
		await waitForHeatmap(container);
		await showSelect(axis).selectOptions("content");
		await expect
			.poll(() => param(lastRequest(), showParam(axis)))
			.toBe("content");
		await categorySelect(axis).selectOptions("topic");
		const categoryParam = axis === "Rows" ? "row_category" : "col_category";
		await expect
			.poll(() => param(lastRequest(), categoryParam))
			.toBe("topic");
		await expect.poll(() => showSelect(axis).elements().length).toBe(0);
	}

	it.each(AXES)(
		"shows the $axis show again with Node selected after Topics changes to Ontology nodes",
		async ({ axis }) => {
			const { container } = await renderExplorer();
			await switchToTopicsAfterContent(container, axis);
			await categorySelect(axis).selectOptions("node");
			const categoryParam =
				axis === "Rows" ? "row_category" : "col_category";
			await expect
				.poll(() => param(lastRequest(), categoryParam))
				.toBe("node");
			await expect.element(showSelect(axis)).toBeVisible();
			expect(selectOptions(showSelect(axis))).toEqual(NODE_SHOWS);
			await expect.element(showSelect(axis)).toHaveValue("node");
			expect(lastRequest().searchParams.has(showParam(axis))).toBe(false);
		},
	);

	it.each(AXES)(
		"shows the $axis show again with Value selected after Topics changes to a metadata category",
		async ({ axis }) => {
			const { container } = await renderExplorer();
			await switchToTopicsAfterContent(container, axis);
			await chooseKey(axis, "annotation_metadata", "sentiment");
			await expect.element(showSelect(axis)).toBeVisible();
			expect(selectOptions(showSelect(axis))).toEqual(METADATA_SHOWS);
			await expect.element(showSelect(axis)).toHaveValue("value");
			expect(lastRequest().searchParams.has(showParam(axis))).toBe(false);
		},
	);

	describe("paging", () => {
		beforeEach(() => {
			responder = pagedResponder;
		});

		it.each(AXES)(
			"returns both axes to the first page when the $axis show changes",
			async ({ axis }) => {
				const { container } = await renderExplorer();
				await waitForHeatmap(container);
				await nextRows().click();
				await expect.element(rowsPager(2, 3)).toBeVisible();
				await nextColumns().click();
				await expect.element(columnsPager(2, 4)).toBeVisible();

				await showSelect(axis).selectOptions("node_content");
				await expect
					.poll(() => param(lastRequest(), showParam(axis)))
					.toBe("node_content");
				await expect.element(rowsPager(1, 3)).toBeVisible();
				await expect.element(columnsPager(1, 4)).toBeVisible();
				expect(param(lastRequest(), "row_cursor")).toBe("1");
				expect(param(lastRequest(), "col_cursor")).toBe("1");
			},
		);

		it("keeps row_show and col_show while paging", async () => {
			const { container } = await renderExplorer();
			await waitForHeatmap(container);
			await showSelect("Rows").selectOptions("content");
			await showSelect("Columns").selectOptions("node_content");
			await expect
				.poll(() => param(lastRequest(), "col_show"))
				.toBe("node_content");
			await nextRows().click();
			await expect.poll(() => rowCursorOf(lastRequest())).toBe("2");
			expect(param(lastRequest(), "row_show")).toBe("content");
			expect(param(lastRequest(), "col_show")).toBe("node_content");
		});
	});
});
