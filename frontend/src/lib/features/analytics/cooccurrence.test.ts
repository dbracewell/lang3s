import { describe, expect, it } from "vitest";

import { buildCooccurrenceMatrix } from "#lib/features/analytics/cooccurrence.ts";

// Story 069-analytics-cooccurrence-heatmap-page.
//   criterion 3: the heatmap is symmetric. Its rows and columns are the items in the response, in the same order
//                on both axes: by total co-occurrence count (the sum of the counts of the pairs an item is in),
//                descending, then alphabetically ascending by plain code-unit comparison (`<`, as the backend
//                orders items, so "Zeta" sorts before "alpha"). Each pair's count is available in both positions,
//                and pairs not in the response (including the diagonal) have no count.

type Row = { item_a: string; item_b: string; count: number };

const row = (item_a: string, item_b: string, count: number): Row => ({
	item_a,
	item_b,
	count,
});

describe("buildCooccurrenceMatrix (story 069, criterion 3)", () => {
	it("returns no items for no rows", () => {
		const matrix = buildCooccurrenceMatrix([]);
		expect(matrix.items).toEqual([]);
		expect(matrix.count("PERSON", "ORG")).toBeUndefined();
	});

	it("lists both items of a single pair, alphabetically when their totals tie", () => {
		const matrix = buildCooccurrenceMatrix([row("ORG", "PERSON", 12)]);
		expect(matrix.items).toEqual(["ORG", "PERSON"]);
	});

	it("returns a pair's count in both positions", () => {
		const matrix = buildCooccurrenceMatrix([row("ORG", "PERSON", 12)]);
		expect(matrix.count("ORG", "PERSON")).toBe(12);
		expect(matrix.count("PERSON", "ORG")).toBe(12);
	});

	it("orders items by total co-occurrence count, descending", () => {
		// Totals: A = 5 + 1 = 6, B = 5 + 3 = 8, C = 3 + 1 = 4.
		const matrix = buildCooccurrenceMatrix([
			row("A", "B", 5),
			row("B", "C", 3),
			row("A", "C", 1),
		]);
		expect(matrix.items).toEqual(["B", "A", "C"]);
	});

	it("sums counts rather than counting pairs", () => {
		// D is in three pairs (total 3); E is in one pair (total 10).
		const matrix = buildCooccurrenceMatrix([
			row("D", "E", 10),
			row("D", "F", 1),
			row("D", "G", 1),
			row("F", "G", 1),
		]);
		// Totals: D = 12, E = 10, F = 2, G = 2.
		expect(matrix.items).toEqual(["D", "E", "F", "G"]);

		const shifted = buildCooccurrenceMatrix([
			row("A", "Z", 10),
			row("A", "M", 1),
			row("M", "Z", 1),
			row("B", "M", 1),
		]);
		// Totals: A = 11, Z = 11, M = 3, B = 1.
		expect(shifted.items).toEqual(["A", "Z", "M", "B"]);
	});

	it("does not depend on the order of the rows", () => {
		const rows = [row("A", "B", 5), row("B", "C", 3), row("A", "C", 1)];
		expect(buildCooccurrenceMatrix([...rows].reverse()).items).toEqual([
			"B",
			"A",
			"C",
		]);
	});

	it("breaks total ties alphabetically ascending", () => {
		// Totals: alpha = 2, beta = 2, gamma = 2, delta = 4, eps = 4.
		const matrix = buildCooccurrenceMatrix([
			row("delta", "eps", 2),
			row("delta", "gamma", 1),
			row("beta", "delta", 1),
			row("eps", "gamma", 1),
			row("alpha", "eps", 1),
			row("alpha", "beta", 1),
		]);
		expect(matrix.items).toEqual([
			"delta",
			"eps",
			"alpha",
			"beta",
			"gamma",
		]);
	});

	it("breaks ties by plain code-unit order, so uppercase sorts before lowercase", () => {
		const matrix = buildCooccurrenceMatrix([row("Zeta", "alpha", 4)]);
		expect(matrix.items).toEqual(["Zeta", "alpha"]);
	});

	it("lists each item once", () => {
		const matrix = buildCooccurrenceMatrix([
			row("A", "B", 2),
			row("A", "C", 2),
			row("B", "C", 2),
		]);
		expect(matrix.items).toEqual(["A", "B", "C"]);
		expect(new Set(matrix.items).size).toBe(matrix.items.length);
	});

	it("has no count for a pair that is not in the response, in either position", () => {
		const matrix = buildCooccurrenceMatrix([
			row("A", "B", 5),
			row("B", "C", 3),
		]);
		expect(matrix.count("A", "C")).toBeUndefined();
		expect(matrix.count("C", "A")).toBeUndefined();
	});

	it("has no count on the diagonal", () => {
		const matrix = buildCooccurrenceMatrix([
			row("A", "B", 5),
			row("B", "C", 3),
		]);
		for (const item of matrix.items) {
			expect(matrix.count(item, item)).toBeUndefined();
		}
	});

	it("has no count for an item that is not in the response", () => {
		const matrix = buildCooccurrenceMatrix([row("A", "B", 5)]);
		expect(matrix.count("A", "X")).toBeUndefined();
		expect(matrix.count("X", "A")).toBeUndefined();
	});

	it("keeps each pair's own count", () => {
		const matrix = buildCooccurrenceMatrix([
			row("A", "B", 5),
			row("B", "C", 3),
			row("A", "C", 1),
		]);
		expect(matrix.count("A", "B")).toBe(5);
		expect(matrix.count("B", "A")).toBe(5);
		expect(matrix.count("B", "C")).toBe(3);
		expect(matrix.count("C", "B")).toBe(3);
		expect(matrix.count("A", "C")).toBe(1);
		expect(matrix.count("C", "A")).toBe(1);
	});

	it("keeps items whose names look like HTML or object keys as plain strings", () => {
		const payload = "<img src=x onerror=alert(1)>";
		const matrix = buildCooccurrenceMatrix([
			row(payload, "constructor", 2),
		]);
		expect(matrix.items).toEqual([payload, "constructor"]);
		expect(matrix.count(payload, "constructor")).toBe(2);
		expect(matrix.count("constructor", payload)).toBe(2);
		expect(matrix.count("toString", payload)).toBeUndefined();
	});

	it("does not mutate the rows", () => {
		const rows = [row("B", "C", 3), row("A", "B", 5)];
		const copy = structuredClone(rows);
		buildCooccurrenceMatrix(rows);
		expect(rows).toEqual(copy);
	});
});
