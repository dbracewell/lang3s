import { describe, expect, it, vi } from "vitest";
import { page } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import CooccurrenceHeatmap from "#lib/features/analytics/components/cooccurrence-heatmap.svelte";
import { CooccurrenceHeatmap as BarrelHeatmap } from "#lib/features/analytics/index.ts";

// Story 069-analytics-cooccurrence-heatmap-page.
//   criterion 3: the heatmap is symmetric; rows and columns are the response's items in the same order on both
//                axes (by total co-occurrence count, then alphabetically); each pair's count is shown in both
//                positions; pairs not in the response, and the diagonal, are empty.
//   criterion 4: each cell for a pair has the accessible label "<row item> and <column item>: <count>", and the
//                same counts are in a table for screen readers (columns "Item A", "Item B", "Count", one row per
//                pair in response order).
//   criterion 5: item labels are text; an item named `<img src=x onerror=alert(1)>` appears as literal text and
//                the component adds no element.
//   criterion 7: the heatmap is a component in `features/analytics/components/`, exported from the barrel.
// The axis headers are found by their accessible roles (`columnheader`, `rowheader`) outside the screen-reader
// table, so the tests do not fix the heatmap's visual markup.

vi.mock("$app/env/public", () => ({
	PUBLIC_BACKEND_URL: "http://backend.test/api/py",
}));

vi.mock("#lib/features/auth/auth-client.ts", () => ({
	authClient: {
		token: async () => ({ data: { token: "test-token" } }),
	},
}));

type Row = { item_a: string; item_b: string; count: number };

const row = (item_a: string, item_b: string, count: number): Row => ({
	item_a,
	item_b,
	count,
});

// Totals: B = 5 + 3 = 8, A = 5 + 1 = 6, C = 3 + 1 = 4, D = 2 (only with E), E = 2.
// Response order: count desc, then item_a, item_b.
const ROWS: Row[] = [
	row("A", "B", 5),
	row("B", "C", 3),
	row("D", "E", 2),
	row("A", "C", 1),
];
const ORDER = ["B", "A", "C", "D", "E"];

const PAIR_LABEL = /^.+ and .+: \d+$/;

function renderHeatmap(rows: Row[], component = CooccurrenceHeatmap) {
	return render(component, { rows });
}

const label = (text: string) => page.getByLabelText(text, { exact: true });

/** The screen-reader table: the table that has a "Count" column header. */
function srTable(): HTMLTableElement {
	const tables = page
		.getByRole("table")
		.elements()
		.filter((table) =>
			[...table.querySelectorAll("th")].some(
				(th) => th.textContent?.trim() === "Count",
			),
		);
	expect(tables).toHaveLength(1);
	return tables[0] as HTMLTableElement;
}

function srHeaders(): string[] {
	return [...srTable().querySelectorAll("thead th")].map(
		(th) => th.textContent?.trim() ?? "",
	);
}

function srRows(): string[][] {
	return [...srTable().querySelectorAll("tbody tr")].map((tr) =>
		[...tr.querySelectorAll("th, td")].map(
			(cell) => cell.textContent?.trim() ?? "",
		),
	);
}

/** Texts of the heatmap's headers with a role, outside the screen-reader table, that name an item. */
function axisHeaders(role: "columnheader" | "rowheader", items: string[]) {
	const table = srTable();
	return page
		.getByRole(role)
		.elements()
		.filter((el) => !table.contains(el))
		.map((el) => el.textContent?.trim() ?? "")
		.filter((text) => items.includes(text));
}

/** The labels of the heatmap's pair cells, in document order. */
function pairLabels(): string[] {
	return page
		.getByLabelText(PAIR_LABEL)
		.elements()
		.map((el) => el.getAttribute("aria-label") ?? el.textContent ?? "");
}

/** Texts of the heatmap's data cells (`td`, `cell` or `gridcell`) outside the screen-reader table, in document order. */
function gridCellTexts(container: HTMLElement): string[] {
	const table = srTable();
	return [
		...container.querySelectorAll('td, [role="cell"], [role="gridcell"]'),
	]
		.filter((cell) => !table.contains(cell))
		.map((cell) => cell.textContent?.trim() ?? "");
}

describe("CooccurrenceHeatmap", () => {
	it("is exported from the analytics feature barrel (criterion 7)", async () => {
		expect(BarrelHeatmap).toBe(CooccurrenceHeatmap);
		renderHeatmap([row("ORG", "PERSON", 12)], BarrelHeatmap);
		await expect.element(label("PERSON and ORG: 12")).toBeInTheDocument();
	});

	describe("symmetric grid (criterion 3)", () => {
		it("uses the items as column headers ordered by total count, then alphabetically", async () => {
			renderHeatmap(ROWS);
			await expect.element(label("B and A: 5")).toBeInTheDocument();
			expect(axisHeaders("columnheader", ORDER)).toEqual(ORDER);
		});

		it("uses the same items in the same order as row headers", async () => {
			renderHeatmap(ROWS);
			await expect.element(label("B and A: 5")).toBeInTheDocument();
			expect(axisHeaders("rowheader", ORDER)).toEqual(ORDER);
		});

		it("lays the pair cells out row by row, with columns in the axis order", async () => {
			renderHeatmap(ROWS);
			await expect.element(label("B and A: 5")).toBeInTheDocument();
			expect(pairLabels()).toEqual([
				"B and A: 5",
				"B and C: 3",
				"A and B: 5",
				"A and C: 1",
				"C and B: 3",
				"C and A: 1",
				"D and E: 2",
				"E and D: 2",
			]);
		});

		it("shows each pair's count in both positions", async () => {
			renderHeatmap([row("ORG", "PERSON", 12)]);
			const forward = label("PERSON and ORG: 12");
			const backward = label("ORG and PERSON: 12");
			await expect.element(forward).toBeInTheDocument();
			await expect.element(backward).toBeInTheDocument();
			expect(forward.element().textContent?.trim()).toBe("12");
			expect(backward.element().textContent?.trim()).toBe("12");
		});

		it("breaks a total tie alphabetically on both axes", async () => {
			renderHeatmap([row("ORG", "PERSON", 12)]);
			await expect
				.element(label("PERSON and ORG: 12"))
				.toBeInTheDocument();
			const items = ["ORG", "PERSON"];
			expect(axisHeaders("columnheader", items)).toEqual(items);
			expect(axisHeaders("rowheader", items)).toEqual(items);
			expect(pairLabels()).toEqual([
				"ORG and PERSON: 12",
				"PERSON and ORG: 12",
			]);
		});

		it("leaves pairs that are not in the response empty", async () => {
			renderHeatmap(ROWS);
			await expect.element(label("B and A: 5")).toBeInTheDocument();
			for (const [a, b] of [
				["A", "D"],
				["D", "A"],
				["B", "E"],
				["E", "C"],
			]) {
				expect(
					page
						.getByLabelText(new RegExp(`^${a} and ${b}:`))
						.elements(),
				).toHaveLength(0);
			}
		});

		it("leaves the diagonal empty", async () => {
			renderHeatmap(ROWS);
			await expect.element(label("B and A: 5")).toBeInTheDocument();
			for (const item of ORDER) {
				expect(
					page
						.getByLabelText(new RegExp(`^${item} and ${item}:`))
						.elements(),
				).toHaveLength(0);
			}
		});

		it("labels exactly two cells per pair", async () => {
			renderHeatmap(ROWS);
			await expect.element(label("B and A: 5")).toBeInTheDocument();
			expect(pairLabels()).toHaveLength(ROWS.length * 2);
		});

		it("has one cell per item pair, row by row, with counts in both positions and empty cells elsewhere", async () => {
			const { container } = renderHeatmap(ROWS);
			await expect.element(label("B and A: 5")).toBeInTheDocument();
			// Rows and columns in the order B, A, C, D, E.
			expect(gridCellTexts(container)).toEqual([
				...["", "5", "3", "", ""],
				...["5", "", "1", "", ""],
				...["3", "1", "", "", ""],
				...["", "", "", "", "2"],
				...["", "", "", "2", ""],
			]);
		});
	});

	describe("accessible labels and screen-reader table (criterion 4)", () => {
		it("labels cells as '<row item> and <column item>: <count>'", async () => {
			renderHeatmap([row("ORG", "PERSON", 12)]);
			await expect
				.element(label("PERSON and ORG: 12"))
				.toBeInTheDocument();
			await expect
				.element(label("ORG and PERSON: 12"))
				.toBeInTheDocument();
		});

		it("has a table with Item A, Item B and Count columns", async () => {
			renderHeatmap(ROWS);
			await expect.element(label("B and A: 5")).toBeInTheDocument();
			expect(srHeaders()).toEqual(["Item A", "Item B", "Count"]);
		});

		it("lists one row per pair, in response order, with the same counts", async () => {
			renderHeatmap(ROWS);
			await expect.element(label("B and A: 5")).toBeInTheDocument();
			expect(srRows()).toEqual([
				["A", "B", "5"],
				["B", "C", "3"],
				["D", "E", "2"],
				["A", "C", "1"],
			]);
		});

		it("lists a single pair once", async () => {
			renderHeatmap([row("ORG", "PERSON", 12)]);
			await expect
				.element(label("PERSON and ORG: 12"))
				.toBeInTheDocument();
			expect(srRows()).toEqual([["ORG", "PERSON", "12"]]);
		});
	});

	describe("item labels are text (criterion 5)", () => {
		const payload = "<img src=x onerror=alert(1)>";

		it("shows an HTML-looking item as literal text and adds no element", async () => {
			const { container } = renderHeatmap([row(payload, "ORG", 3)]);
			await expect
				.element(label(`ORG and ${payload}: 3`))
				.toBeInTheDocument();
			await expect
				.element(label(`${payload} and ORG: 3`))
				.toBeInTheDocument();
			await expect
				.element(page.getByText(payload, { exact: true }).first())
				.toBeInTheDocument();
			expect(container.querySelector("img")).toBeNull();
			expect(document.querySelector("img")).toBeNull();
			expect(container.innerHTML).not.toContain("<img");
		});

		it("uses the HTML-looking item as a header on both axes and in the table", async () => {
			const items = [payload, "ORG"];
			renderHeatmap([row(payload, "ORG", 3)]);
			await expect
				.element(label(`ORG and ${payload}: 3`))
				.toBeInTheDocument();
			expect(axisHeaders("columnheader", items)).toEqual(items);
			expect(axisHeaders("rowheader", items)).toEqual(items);
			expect(srRows()).toEqual([[payload, "ORG", "3"]]);
		});
	});
});
