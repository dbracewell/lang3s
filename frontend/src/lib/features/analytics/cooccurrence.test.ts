import { describe, expect, it } from "vitest";

import * as cooccurrence from "#lib/features/analytics/cooccurrence.ts";
import { buildCellLookup } from "#lib/features/analytics/cooccurrence.ts";

// Story 080-analytics-cooccurrence-page-two-axis.
//   criterion 3: the heatmap looks each cell up by the row item and the column item (`item` values, not labels),
//                and a missing cell shows as 0. `buildCellLookup(cells)` returns `(row, column) => number`: the
//                count of the cell whose `row` is `row` and whose `column` is `column`, or 0 when the response has
//                no such cell. The matrix is no longer symmetric (rows and columns are different categories), so
//                `(a, b)` and `(b, a)` are different cells, and the story 069 `buildCooccurrenceMatrix` is removed.

type Cell = { row: string; column: string; count: number };

const cell = (row: string, column: string, count: number): Cell => ({
	row,
	column,
	count,
});

describe("removed symmetric matrix (story 080, criterion 3)", () => {
	it("no longer exports buildCooccurrenceMatrix", () => {
		expect(cooccurrence).not.toHaveProperty("buildCooccurrenceMatrix");
	});
});

describe("buildCellLookup (story 080, criterion 3)", () => {
	it("returns 0 for any pair when there are no cells", () => {
		const count = buildCellLookup([]);
		expect(count("ALL.Entity.Person", "Reuters")).toBe(0);
		expect(count("", "")).toBe(0);
	});

	it("returns the count of a cell by its row and column items", () => {
		const count = buildCellLookup([
			cell("ALL.Entity.Person", "Reuters", 12),
			cell("ALL.Entity.Org", "Reuters", 7),
			cell("ALL.Entity.Person", "AP", 3),
		]);
		expect(count("ALL.Entity.Person", "Reuters")).toBe(12);
		expect(count("ALL.Entity.Org", "Reuters")).toBe(7);
		expect(count("ALL.Entity.Person", "AP")).toBe(3);
	});

	it("returns 0 for a missing cell between known items", () => {
		const count = buildCellLookup([
			cell("ALL.Entity.Person", "Reuters", 12),
			cell("ALL.Entity.Org", "AP", 7),
		]);
		expect(count("ALL.Entity.Org", "Reuters")).toBe(0);
		expect(count("ALL.Entity.Person", "AP")).toBe(0);
	});

	it("returns 0 for items that are not in any cell", () => {
		const count = buildCellLookup([cell("A", "B", 5)]);
		expect(count("A", "X")).toBe(0);
		expect(count("X", "B")).toBe(0);
		expect(count("X", "Y")).toBe(0);
	});

	it("is not symmetric: the row and column are not swapped", () => {
		const count = buildCellLookup([cell("A", "B", 5)]);
		expect(count("A", "B")).toBe(5);
		expect(count("B", "A")).toBe(0);
	});

	it("keeps both directions when both cells are in the response", () => {
		const count = buildCellLookup([cell("A", "B", 5), cell("B", "A", 2)]);
		expect(count("A", "B")).toBe(5);
		expect(count("B", "A")).toBe(2);
	});

	it("returns the count of a diagonal cell when present", () => {
		const count = buildCellLookup([cell("A", "A", 4)]);
		expect(count("A", "A")).toBe(4);
		expect(count("B", "B")).toBe(0);
	});

	it("returns an explicit zero count as 0", () => {
		const count = buildCellLookup([cell("A", "B", 0)]);
		expect(count("A", "B")).toBe(0);
	});

	it("always returns a number", () => {
		const count = buildCellLookup([cell("A", "B", 5)]);
		expect(typeof count("A", "B")).toBe("number");
		expect(typeof count("A", "C")).toBe("number");
		expect(typeof count("toString", "valueOf")).toBe("number");
	});

	it.each(["|", ":", ",", " ", "\t", "\u0000", "/", ".", "-", "->"])(
		"does not mix up items that contain the separator %j",
		(sep) => {
			const count = buildCellLookup([
				cell(`a${sep}b`, "c", 1),
				cell("a", `b${sep}c`, 2),
			]);
			expect(count(`a${sep}b`, "c")).toBe(1);
			expect(count("a", `b${sep}c`)).toBe(2);
			expect(count("a", "b")).toBe(0);
			expect(count("b", "c")).toBe(0);
		},
	);

	it("treats items that look like object keys as plain strings", () => {
		const count = buildCellLookup([
			cell("constructor", "__proto__", 3),
			cell("toString", "hasOwnProperty", 4),
		]);
		expect(count("constructor", "__proto__")).toBe(3);
		expect(count("toString", "hasOwnProperty")).toBe(4);
		expect(count("__proto__", "constructor")).toBe(0);
		expect(count("valueOf", "toString")).toBe(0);
		expect(count("constructor", "constructor")).toBe(0);
		expect(count("hasOwnProperty", "__proto__")).toBe(0);
	});

	it("treats HTML-looking items as plain strings", () => {
		const payload = "<img src=x onerror=alert(1)>";
		const count = buildCellLookup([cell(payload, "ORG", 2)]);
		expect(count(payload, "ORG")).toBe(2);
		expect(count("ORG", payload)).toBe(0);
	});

	it("looks up by item, so cells are told apart when items share a label", () => {
		// Two nodes named "Person" have different items.
		const count = buildCellLookup([
			cell("ALL.Entity.Person", "doc", 3),
			cell("ALL.Role.Person", "doc", 9),
		]);
		expect(count("ALL.Entity.Person", "doc")).toBe(3);
		expect(count("ALL.Role.Person", "doc")).toBe(9);
		expect(count("Person", "doc")).toBe(0);
	});

	it("does not mutate the cells", () => {
		const cells = [cell("B", "C", 3), cell("A", "B", 5)];
		const copy = structuredClone(cells);
		buildCellLookup(cells);
		expect(cells).toEqual(copy);
	});

	it("does not change when the cells array changes later", () => {
		const cells = [cell("A", "B", 5)];
		const count = buildCellLookup(cells);
		cells[0]!.count = 99;
		cells.push(cell("C", "D", 1));
		expect(count("A", "B")).toBe(5);
		expect(count("C", "D")).toBe(0);
	});
});
