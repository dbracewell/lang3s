import { describe, expect, it } from "vitest";
import {
	AnnotationColors,
	DEFAULT_ONTOLOGY_COLOR,
} from "#lib/features/common/constants.ts";
import {
	kbEntityIdSchema,
	kbOffsetToPage,
	parseKbEntityId,
} from "#lib/features/kb/schemas.ts";
import {
	getOntologyBadgeClass,
	isValidKbOrderBy,
} from "#lib/features/kb/types.ts";

describe("kbEntityIdSchema and parseKbEntityId", () => {
	it("accepts positive integer strings and numbers", () => {
		expect(kbEntityIdSchema.safeParse("42").success).toBe(true);
		expect(parseKbEntityId("42")).toBe(42);
		expect(parseKbEntityId("1")).toBe(1);
	});

	it("rejects zero, negative, fractional, and non-numeric IDs", () => {
		expect(parseKbEntityId("0")).toBeNull();
		expect(parseKbEntityId("-3")).toBeNull();
		expect(parseKbEntityId("1.5")).toBeNull();
		expect(parseKbEntityId("12abc")).toBeNull();
		expect(parseKbEntityId("abc12")).toBeNull();
		expect(parseKbEntityId("abc")).toBeNull();
		expect(parseKbEntityId("")).toBeNull();
	});
});

describe("kbOffsetToPage", () => {
	it("converts zero-based offsets to 1-based page cursors", () => {
		expect(kbOffsetToPage(0, 20)).toBe(1);
		expect(kbOffsetToPage(20, 20)).toBe(2);
		expect(kbOffsetToPage(45, 20)).toBe(3);
	});

	it("clamps negative offsets to page 1", () => {
		expect(kbOffsetToPage(-10, 20)).toBe(1);
	});
});

describe("isValidKbOrderBy", () => {
	it("accepts supported KB sort keys", () => {
		expect(isValidKbOrderBy("mention_count")).toBe(true);
		expect(isValidKbOrderBy("document_count")).toBe(true);
		expect(isValidKbOrderBy("canonical_name")).toBe(true);
	});

	it("rejects unknown or null sort keys", () => {
		expect(isValidKbOrderBy(null)).toBe(false);
		expect(isValidKbOrderBy("")).toBe(false);
		expect(isValidKbOrderBy("sentence_count")).toBe(false);
	});
});

describe("getOntologyBadgeClass", () => {
	it("returns the matching AnnotationColors class for known colors", () => {
		expect(getOntologyBadgeClass("BLUE")).toBe(AnnotationColors.BLUE);
		expect(getOntologyBadgeClass("GREEN")).toBe(AnnotationColors.GREEN);
	});

	it("falls back to DEFAULT_ONTOLOGY_COLOR for null, undefined, or unknown colors", () => {
		expect(getOntologyBadgeClass(null)).toBe(
			AnnotationColors[DEFAULT_ONTOLOGY_COLOR],
		);
		expect(getOntologyBadgeClass(undefined)).toBe(
			AnnotationColors[DEFAULT_ONTOLOGY_COLOR],
		);
		expect(getOntologyBadgeClass("NOT_A_COLOR")).toBe(
			AnnotationColors[DEFAULT_ONTOLOGY_COLOR],
		);
	});
});
