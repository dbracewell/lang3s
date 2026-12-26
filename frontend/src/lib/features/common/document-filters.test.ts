import { describe, expect, it } from "vitest";
import {
	documentFilterQuery,
	parseDocumentFilters,
	type DocumentFilters,
} from "#lib/features/common/document-filters.ts";

// One character outside the BMP: two UTF-16 units, but one character for the API.
const CLEF = "\u{1D11E}";

describe("parseDocumentFilters", () => {
	it.each<[string, DocumentFilters]>([
		["", {}],
		["topic=Climate", { topic: "Climate" }],
		["kb_id=12", { kbId: 12 }],
		["topic=Climate&kb_id=12", { topic: "Climate", kbId: 12 }],
		["topic=+Climate+", { topic: " Climate " }],
		["cursor=2&kbId=3", {}],
	])("reads %j", (search, expected) => {
		expect(parseDocumentFilters(new URLSearchParams(search))).toEqual(
			expected,
		);
	});

	it.each<[string, string, string | undefined]>([
		["an empty topic", "", undefined],
		["255 characters", "x".repeat(255), "x".repeat(255)],
		["256 characters", "x".repeat(256), undefined],
		["255 non-BMP characters", CLEF.repeat(255), CLEF.repeat(255)],
		["256 non-BMP characters", CLEF.repeat(256), undefined],
	])("limits the topic like the API: %s", (_name, topic, expected) => {
		const filters = parseDocumentFilters(
			new URLSearchParams({ topic, kb_id: "12" }),
		);

		expect(filters).toEqual(
			expected === undefined
				? { kbId: 12 }
				: { topic: expected, kbId: 12 },
		);
	});

	it.each([
		"",
		"0",
		"-1",
		"+5",
		" 5",
		"1.5",
		"1e3",
		"0x10",
		"12abc",
		"9007199254740992",
	])("leaves out kb_id %j but keeps the topic", (kbId) => {
		expect(
			parseDocumentFilters(
				new URLSearchParams({ topic: "Climate", kb_id: kbId }),
			),
		).toEqual({ topic: "Climate" });
	});
});

describe("documentFilterQuery", () => {
	it("is empty without filters", () => {
		expect(documentFilterQuery({})).toBe("");
	});

	it("leaves out a filter that is not set", () => {
		expect(documentFilterQuery({ topic: undefined, kbId: 12 })).toBe(
			"?kb_id=12",
		);
	});

	it.each<DocumentFilters>([
		{ topic: "Climate" },
		{ kbId: 9007199254740991 },
		{ topic: "R&D #1", kbId: 12 },
		{ topic: "a+b = 50%?" },
		{ topic: "%26 is not &" },
		{ topic: " Énergie 日本 " },
	])("round-trips %j through a URL", (filters) => {
		const url = new URL(
			`/documents${documentFilterQuery(filters)}`,
			"http://localhost",
		);

		expect(url.pathname).toBe("/documents");
		expect(url.hash).toBe("");
		expect(parseDocumentFilters(url.searchParams)).toEqual(filters);
	});
});
