import { describe, expect, it } from "vitest";
import { isValidOrderBy, ORDER_BY_MAP } from "./types.ts";

describe("analytics entity count types", () => {
	it("maps all valid EntityCountOrderBy keys", () => {
		expect(ORDER_BY_MAP).toEqual({
			mention_count: true,
			sentence_count: true,
			document_count: true,
			mentions_per_document: true,
		});
	});

	it.each([
		"mention_count",
		"sentence_count",
		"document_count",
		"mentions_per_document",
	] as const)("accepts valid order_by value %s", (value) => {
		expect(isValidOrderBy(value)).toBe(true);
	});

	it.each([
		null,
		"",
		"unknown",
		"mention_count ",
		"toString",
		"constructor",
		"__proto__",
	])("rejects invalid order_by value %s", (value) => {
		expect(isValidOrderBy(value)).toBe(false);
	});
});
