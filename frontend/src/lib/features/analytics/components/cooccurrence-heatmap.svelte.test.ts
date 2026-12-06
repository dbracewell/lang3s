import { describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import CooccurrenceHeatmap from "#lib/features/analytics/components/cooccurrence-heatmap.svelte";
import { CooccurrenceHeatmap as BarrelHeatmap } from "#lib/features/analytics/index.ts";

// Story 080-analytics-cooccurrence-page-two-axis.
//   criterion 3: the heatmap takes `{ rows, columns, cells }` (the current row page, the current column page and
//                the response cells). It draws one row per row item, in the given order, with the row's `label` in
//                a row header (`th scope="row"`), and one column per column item, in the given order, with the
//                column's `label` in a column header (`th scope="col"`) across the top. Each cell shows the count
//                of the response cell whose `row` and `column` are the row's and the column's `item` (not label);
//                a missing cell shows "0". Labels and tooltips are text: a label such as
//                `<img src=x onerror=...>` appears literally and no element is injected.
// The heatmap is found as the table that has row headers (`th[scope=row]`); extra screen-reader tables without row
// headers are allowed. Column headers are that table's `thead th[scope=col]`; rows are its `tbody tr`, each with one
// `th[scope=row]` and one `td` per column.
// Review items (approved by the human after Phase 4):
//   T2: the row header, column header and each cell carry a `title` tooltip holding the literal label text (an
//       HTML-looking label stays text); a missing cell's tooltip names the row label, the column label and 0.
// Story 084-analytics-pages-topic-category.
//   criterion 4: topic rows and columns (opaque topic ids as `item`, topic names as `label`) show only the label in
//                the row and column headers and tooltips, never the id, and an HTML-looking topic name stays text.

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

type Item = { item: string; label: string; count: number };
type Cell = { row: string; column: string; count: number };

const item = (id: string, label: string, count = 1): Item => ({
	item: id,
	label,
	count,
});
const cell = (row: string, column: string, count: number): Cell => ({
	row,
	column,
	count,
});

const ROWS: Item[] = [
	item("ALL.Entity.Person", "Person", 30),
	item("ALL.Entity.Org", "Organization", 20),
	item("ALL.Entity.Place", "Place", 10),
];
const COLUMNS: Item[] = [
	item("reuters", "Reuters", 40),
	item("ap", "Associated Press", 15),
];
const CELLS: Cell[] = [
	cell("ALL.Entity.Person", "reuters", 12),
	cell("ALL.Entity.Person", "ap", 3),
	cell("ALL.Entity.Org", "reuters", 7),
	// Org/AP, Place/Reuters and Place/AP are missing.
];

function renderHeatmap(
	props: { rows: Item[]; columns: Item[]; cells: Cell[] },
	component = CooccurrenceHeatmap,
) {
	return render(component, props);
}

/** The heatmap table: the one with row headers. */
function heatmap(container: HTMLElement): HTMLTableElement {
	const tables = [...container.querySelectorAll("table")].filter(
		(table) => table.querySelector('th[scope="row"]') !== null,
	);
	expect(tables).toHaveLength(1);
	return tables[0]!;
}

const text = (el: Element) => el.textContent?.trim() ?? "";

function columnHeaders(container: HTMLElement): string[] {
	return [
		...heatmap(container).querySelectorAll('thead th[scope="col"]'),
	].map(text);
}

function rowHeaders(container: HTMLElement): string[] {
	return [
		...heatmap(container).querySelectorAll('tbody th[scope="row"]'),
	].map(text);
}

/** Each body row as [row header, ...cell texts]. */
function grid(container: HTMLElement): string[][] {
	return [...heatmap(container).querySelectorAll("tbody tr")].map((tr) => [
		text(tr.querySelector('th[scope="row"]')!),
		...[...tr.querySelectorAll("td")].map(text),
	]);
}

async function waitForHeatmap(container: HTMLElement) {
	await expect
		.poll(() => container.querySelectorAll('table th[scope="row"]').length)
		.toBeGreaterThan(0);
}

describe("CooccurrenceHeatmap (story 080, criterion 3)", () => {
	it("is exported from the analytics feature barrel", async () => {
		expect(BarrelHeatmap).toBe(CooccurrenceHeatmap);
		const { container } = renderHeatmap(
			{ rows: ROWS, columns: COLUMNS, cells: CELLS },
			BarrelHeatmap,
		);
		await waitForHeatmap(container);
		expect(rowHeaders(container)).toEqual([
			"Person",
			"Organization",
			"Place",
		]);
	});

	it("draws the row labels down the side in the given order", async () => {
		const { container } = renderHeatmap({
			rows: ROWS,
			columns: COLUMNS,
			cells: CELLS,
		});
		await waitForHeatmap(container);
		expect(rowHeaders(container)).toEqual([
			"Person",
			"Organization",
			"Place",
		]);
	});

	it("draws the column labels across the top in the given order", async () => {
		const { container } = renderHeatmap({
			rows: ROWS,
			columns: COLUMNS,
			cells: CELLS,
		});
		await waitForHeatmap(container);
		expect(columnHeaders(container)).toEqual([
			"Reuters",
			"Associated Press",
		]);
	});

	it("keeps the given order rather than sorting by label or count", async () => {
		const rows = [item("z", "Zulu", 1), item("a", "Alpha", 9)];
		const columns = [item("y", "Yankee", 2), item("b", "Bravo", 8)];
		const { container } = renderHeatmap({ rows, columns, cells: [] });
		await waitForHeatmap(container);
		expect(rowHeaders(container)).toEqual(["Zulu", "Alpha"]);
		expect(columnHeaders(container)).toEqual(["Yankee", "Bravo"]);
	});

	it("uses the label, not the item, in the headers", async () => {
		const { container } = renderHeatmap({
			rows: ROWS,
			columns: COLUMNS,
			cells: CELLS,
		});
		await waitForHeatmap(container);
		expect(heatmap(container).textContent).not.toContain(
			"ALL.Entity.Person",
		);
		expect(columnHeaders(container)).not.toContain("reuters");
	});

	it("shows each cell's count at its row and column, and 0 for missing cells", async () => {
		const { container } = renderHeatmap({
			rows: ROWS,
			columns: COLUMNS,
			cells: CELLS,
		});
		await waitForHeatmap(container);
		expect(grid(container)).toEqual([
			["Person", "12", "3"],
			["Organization", "7", "0"],
			["Place", "0", "0"],
		]);
	});

	it("shows 0 in every cell when there are no cells", async () => {
		const { container } = renderHeatmap({
			rows: ROWS,
			columns: COLUMNS,
			cells: [],
		});
		await waitForHeatmap(container);
		expect(grid(container)).toEqual([
			["Person", "0", "0"],
			["Organization", "0", "0"],
			["Place", "0", "0"],
		]);
	});

	it("looks cells up by row then column, not the other way round", async () => {
		// Same items on both axes; only the (a, b) cell is present.
		const both = [item("a", "A"), item("b", "B")];
		const { container } = renderHeatmap({
			rows: both,
			columns: both,
			cells: [cell("a", "b", 5)],
		});
		await waitForHeatmap(container);
		expect(grid(container)).toEqual([
			["A", "0", "5"],
			["B", "0", "0"],
		]);
	});

	it("looks cells up by item, not label", async () => {
		// The cells reference items; a cell keyed by a label must not match.
		const { container } = renderHeatmap({
			rows: [item("ALL.Entity.Person", "Person")],
			columns: [item("reuters", "Reuters")],
			cells: [cell("Person", "Reuters", 99)],
		});
		await waitForHeatmap(container);
		expect(grid(container)).toEqual([["Person", "0"]]);
	});

	it("ignores cells for items that are not on the current pages", async () => {
		const { container } = renderHeatmap({
			rows: [item("a", "A")],
			columns: [item("x", "X")],
			cells: [cell("a", "x", 1), cell("b", "x", 2), cell("a", "y", 3)],
		});
		await waitForHeatmap(container);
		expect(grid(container)).toEqual([["A", "1"]]);
		expect(rowHeaders(container)).toEqual(["A"]);
		expect(columnHeaders(container)).toEqual(["X"]);
	});

	it("draws separate rows and columns for items that share a label", async () => {
		const { container } = renderHeatmap({
			rows: [
				item("ALL.Entity.Person", "Person"),
				item("ALL.Role.Person", "Person"),
			],
			columns: [item("d1", "Doc"), item("d2", "Doc")],
			cells: [
				cell("ALL.Entity.Person", "d2", 4),
				cell("ALL.Role.Person", "d1", 6),
			],
		});
		await waitForHeatmap(container);
		expect(grid(container)).toEqual([
			["Person", "0", "4"],
			["Person", "6", "0"],
		]);
		expect(columnHeaders(container)).toEqual(["Doc", "Doc"]);
	});

	it("draws a single row and column", async () => {
		const { container } = renderHeatmap({
			rows: [item("a", "A")],
			columns: [item("x", "X")],
			cells: [cell("a", "x", 42)],
		});
		await waitForHeatmap(container);
		expect(grid(container)).toEqual([["A", "42"]]);
	});

	describe("labels and tooltips are text", () => {
		const payload = `<img src=x onerror="window.__xss=1">`;
		const bold = `<b id="injected">bold</b>`;

		it("shows HTML-looking row and column labels literally and injects no element", async () => {
			const { container } = renderHeatmap({
				rows: [item("r", payload)],
				columns: [item("c", bold)],
				cells: [cell("r", "c", 3)],
			});
			await waitForHeatmap(container);
			expect(rowHeaders(container)).toEqual([payload]);
			expect(columnHeaders(container)).toEqual([bold]);
			await expect
				.element(page.getByText(payload, { exact: true }).first())
				.toBeInTheDocument();
			expect(container.querySelector("img")).toBeNull();
			expect(container.querySelector("#injected")).toBeNull();
			expect(document.querySelector("img")).toBeNull();
			expect(
				(window as unknown as { __xss?: number }).__xss,
			).toBeUndefined();
		});

		it("keeps HTML-looking labels literal in tooltips and accessible names (review T2)", async () => {
			const { container } = renderHeatmap({
				rows: [item("r", payload)],
				columns: [item("c", bold)],
				cells: [cell("r", "c", 3)],
			});
			await waitForHeatmap(container);
			const table = heatmap(container);
			const rowHeader = table.querySelector('tbody th[scope="row"]');
			const columnHeader = table.querySelector('thead th[scope="col"]');
			const dataCell = table.querySelector("tbody td");
			// The row header, column header and cell carry tooltips, and each holds the labels as literal text.
			expect(rowHeader?.getAttribute("title")).toContain(payload);
			expect(columnHeader?.getAttribute("title")).toContain(bold);
			const cellTitle = dataCell?.getAttribute("title");
			expect(cellTitle).toContain(payload);
			expect(cellTitle).toContain(bold);
			expect(cellTitle).toMatch(/\b3\b/);
			// Any other title or aria-label that mentions a label holds it as literal text.
			for (const el of container.querySelectorAll(
				"[title], [aria-label]",
			)) {
				for (const attr of ["title", "aria-label"]) {
					const value = el.getAttribute(attr);
					if (value?.includes("img")) {
						expect(value).toContain(payload);
					}
					if (value?.includes("injected")) {
						expect(value).toContain(bold);
					}
				}
			}
			expect(container.querySelector("img")).toBeNull();
			expect(container.querySelector("b")).toBeNull();
		});

		it("gives a missing cell a tooltip naming the row label, column label and 0 (review T2)", async () => {
			const { container } = renderHeatmap({
				rows: [item("r", payload)],
				columns: [item("c", bold)],
				cells: [],
			});
			await waitForHeatmap(container);
			const dataCell = heatmap(container).querySelector("tbody td");
			expect(dataCell?.textContent?.trim()).toBe("0");
			const cellTitle = dataCell?.getAttribute("title");
			expect(cellTitle).toContain(payload);
			expect(cellTitle).toContain(bold);
			expect(cellTitle).toMatch(/\b0\b/);
			expect(container.querySelector("img")).toBeNull();
			expect(container.querySelector("b")).toBeNull();
		});
	});
});

describe("CooccurrenceHeatmap with topics (story 084, criterion 4)", () => {
	const TOPIC_ROWS = [
		item("topic-7f3a91", "Sports", 9),
		item("topic-0b22c4", "Elections", 4),
	];
	const TOPIC_COLUMNS = [
		item("topic-55aa01", "Weather", 6),
		item("topic-91cc3e", "Markets", 3),
	];
	const TOPIC_IDS = [...TOPIC_ROWS, ...TOPIC_COLUMNS].map((t) => t.item);

	it("shows topic labels in the row and column headers", async () => {
		const { container } = renderHeatmap({
			rows: TOPIC_ROWS,
			columns: TOPIC_COLUMNS,
			cells: [cell("topic-7f3a91", "topic-91cc3e", 5)],
		});
		await waitForHeatmap(container);
		expect(rowHeaders(container)).toEqual(["Sports", "Elections"]);
		expect(columnHeaders(container)).toEqual(["Weather", "Markets"]);
		expect(grid(container)).toEqual([
			["Sports", "0", "5"],
			["Elections", "0", "0"],
		]);
	});

	it("never shows a topic id in the text, tooltips or accessible names", async () => {
		const { container } = renderHeatmap({
			rows: TOPIC_ROWS,
			columns: TOPIC_COLUMNS,
			cells: [cell("topic-7f3a91", "topic-55aa01", 2)],
		});
		await waitForHeatmap(container);
		const body = container.textContent ?? "";
		const attrs = [...container.querySelectorAll("*")].flatMap((el) =>
			["title", "aria-label"].map((a) => el.getAttribute(a) ?? ""),
		);
		for (const id of TOPIC_IDS) {
			expect(body).not.toContain(id);
			for (const value of attrs) {
				expect(value).not.toContain(id);
			}
		}
	});

	it("renders an HTML-looking topic name as text in both headers", async () => {
		const rowName = `<b id="topic-row">Sports</b>`;
		const colName = `<i id="topic-col">Weather</i>`;
		const { container } = renderHeatmap({
			rows: [item("topic-1", rowName)],
			columns: [item("topic-2", colName)],
			cells: [cell("topic-1", "topic-2", 1)],
		});
		await waitForHeatmap(container);
		expect(rowHeaders(container)).toEqual([rowName]);
		expect(columnHeaders(container)).toEqual([colName]);
		const table = heatmap(container);
		expect(
			table.querySelector('tbody th[scope="row"]')?.getAttribute("title"),
		).toBe(rowName);
		expect(
			table.querySelector('thead th[scope="col"]')?.getAttribute("title"),
		).toBe(colName);
		expect(container.querySelector("b")).toBeNull();
		expect(container.querySelector("i")).toBeNull();
		expect(container.querySelector("#topic-row")).toBeNull();
		expect(container.querySelector("#topic-col")).toBeNull();
	});
});
