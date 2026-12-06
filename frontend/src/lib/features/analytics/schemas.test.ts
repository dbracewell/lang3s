import { describe, expect, it } from "vitest";

import type { GlobalMetadataBySource } from "#lib/clients/core/types.gen.ts";
import * as schemas from "#lib/features/analytics/schemas.ts";
import {
	annotationCooccurrenceFiltersSchema,
	CATEGORY_UNITS,
	COOCCURRENCE_BY_OPTIONS,
	COUNTS_CATEGORIES,
	fallbackUnit,
	MAX_NODES,
	metadataKeyNames,
	metadataSourceFor,
	nodePathSchema,
	UNIT_OPTIONS,
} from "#lib/features/analytics/schemas.ts";

// Story 079-analytics-counts-page-categories (pure helpers behind the counts page; the browser tests in
// `components/counts-explorer.svelte.test.ts` cover the page itself).
//   criterion 1: the old group_by / Depth / type helpers (`annotationCountsFiltersSchema`, `GROUP_BY_OPTIONS`,
//                `orderGroupBy`, `MAX_GROUP_BY`) are removed with the controls they served.
//   criterion 2: `COUNTS_CATEGORIES` (Ontology nodes, Annotation metadata, Sentence metadata, Document metadata;
//                no topic), `UNIT_OPTIONS` (Mentions, Sentences, Documents), `CATEGORY_UNITS` (story 074 table:
//                node and annotation_metadata allow every unit, sentence_metadata allows sentence and document,
//                document_metadata allows document only) and `fallbackUnit` (keep an allowed unit, else the
//                finest allowed one).
//   criterion 3: `metadataSourceFor` maps a metadata category to its `metadataGetBySource` source, and
//                `metadataKeyNames` lists that source's registered names (sorted, de-duplicated). `nodePathSchema`
//                validates one node path with the API rule (labels of letters, digits, `_` and `-` separated by
//                `.`, trimmed, at most 255 characters) and the existing node message; `MAX_NODES` is the API's cap
//                of 50 paths per request.

type Category = (typeof COUNTS_CATEGORIES)[number]["value"];
type Unit = (typeof UNIT_OPTIONS)[number]["value"];

const NODE_MESSAGE =
	"Node must be labels of letters, digits, _ and - separated by ., at most 255 characters.";

describe("removed counts helpers (story 079, criterion 1)", () => {
	it.each([
		"annotationCountsFiltersSchema",
		"GROUP_BY_OPTIONS",
		"orderGroupBy",
		"MAX_GROUP_BY",
	])("no longer exports %s", (name) => {
		expect(schemas).not.toHaveProperty(name);
	});
});

describe("COUNTS_CATEGORIES (story 079, criterion 2)", () => {
	it("lists the four categories in order with their labels", () => {
		expect(COUNTS_CATEGORIES.map((c) => ({ ...c }))).toEqual([
			{ value: "node", label: "Ontology nodes" },
			{ value: "annotation_metadata", label: "Annotation metadata" },
			{ value: "sentence_metadata", label: "Sentence metadata" },
			{ value: "document_metadata", label: "Document metadata" },
		]);
	});

	it("does not offer topics", () => {
		const values: string[] = COUNTS_CATEGORIES.map((c) => c.value);
		expect(values).not.toContain("topic");
	});
});

describe("UNIT_OPTIONS (story 079, criterion 2)", () => {
	it("lists mention, sentence and document from finest to coarsest with their labels", () => {
		expect(UNIT_OPTIONS.map((u) => ({ ...u }))).toEqual([
			{ value: "mention", label: "Mentions" },
			{ value: "sentence", label: "Sentences" },
			{ value: "document", label: "Documents" },
		]);
	});
});

describe("CATEGORY_UNITS (story 079, criterion 2)", () => {
	it("follows the story 074 table, in UNIT_OPTIONS order", () => {
		expect(
			Object.fromEntries(
				Object.entries(CATEGORY_UNITS).map(([k, v]) => [k, [...v]]),
			),
		).toEqual({
			node: ["mention", "sentence", "document"],
			annotation_metadata: ["mention", "sentence", "document"],
			sentence_metadata: ["sentence", "document"],
			document_metadata: ["document"],
		});
	});

	it("has an entry for every category and nothing else", () => {
		expect(Object.keys(CATEGORY_UNITS).sort()).toEqual(
			COUNTS_CATEGORIES.map((c) => c.value).sort(),
		);
	});
});

describe("fallbackUnit (story 079, criterion 2)", () => {
	it.each([
		["node", "mention", "mention"],
		["node", "sentence", "sentence"],
		["node", "document", "document"],
		["annotation_metadata", "mention", "mention"],
		["annotation_metadata", "sentence", "sentence"],
		["annotation_metadata", "document", "document"],
		["sentence_metadata", "sentence", "sentence"],
		["sentence_metadata", "document", "document"],
		["document_metadata", "document", "document"],
	] as const)("keeps the allowed unit: %s with %s gives %s", (c, u, want) => {
		expect(fallbackUnit(c as Category, u as Unit)).toBe(want);
	});

	it.each([
		["sentence_metadata", "mention", "sentence"],
		["document_metadata", "mention", "document"],
		["document_metadata", "sentence", "document"],
	] as const)(
		"picks the finest allowed unit: %s with %s gives %s",
		(c, u, want) => {
			expect(fallbackUnit(c as Category, u as Unit)).toBe(want);
		},
	);

	it("always returns a unit the category allows", () => {
		for (const { value: category } of COUNTS_CATEGORIES) {
			for (const { value: unit } of UNIT_OPTIONS) {
				const result = fallbackUnit(category, unit);
				expect(CATEGORY_UNITS[category]).toContain(result);
			}
		}
	});
});

describe("metadataSourceFor (story 079, criterion 3)", () => {
	it.each([
		["annotation_metadata", "annotations"],
		["sentence_metadata", "sentences"],
		["document_metadata", "documents"],
	] as const)("maps %s to %s", (category, source) => {
		expect(metadataSourceFor(category as Category)).toBe(source);
	});

	it("has no source for ontology nodes", () => {
		expect(metadataSourceFor("node")).toBeUndefined();
	});
});

describe("metadataKeyNames (story 079, criterion 3)", () => {
	let next = 0;
	const entry = (
		source: "annotation" | "sentence" | "document",
		name: string,
	) => {
		next += 1;
		const id = `00000000-0000-4000-8000-${String(next).padStart(12, "0")}`;
		return [
			id,
			{ id, source, name, data_type: "string" as const },
		] as const;
	};

	const bySource: GlobalMetadataBySource = {
		annotations: Object.fromEntries([
			entry("annotation", "sentiment"),
			entry("annotation", "confidence"),
			entry("annotation", "sentiment"),
		]),
		sentences: Object.fromEntries([
			entry("sentence", "polarity"),
			entry("sentence", "length"),
		]),
		documents: Object.fromEntries([
			entry("document", "year"),
			entry("document", "author"),
			entry("document", "genre"),
		]),
	};

	it.each([
		["annotation_metadata", ["confidence", "sentiment"]],
		["sentence_metadata", ["length", "polarity"]],
		["document_metadata", ["author", "genre", "year"]],
	] as const)(
		"lists the sorted, de-duplicated names of the %s source",
		(category, names) => {
			expect(metadataKeyNames(bySource, category as Category)).toEqual(
				names,
			);
		},
	);

	it("lists nothing for ontology nodes", () => {
		expect(metadataKeyNames(bySource, "node")).toEqual([]);
	});

	it("lists nothing while the metadata is not loaded", () => {
		expect(metadataKeyNames(undefined, "document_metadata")).toEqual([]);
	});

	it("lists nothing for a source with no registered names", () => {
		expect(
			metadataKeyNames(
				{ annotations: {}, sentences: {}, documents: {} },
				"annotation_metadata",
			),
		).toEqual([]);
	});
});

describe("MAX_NODES (story 079, criterion 3)", () => {
	it("matches the API cap of 50 node paths", () => {
		expect(MAX_NODES).toBe(50);
	});
});

describe("nodePathSchema (story 079, criterion 3)", () => {
	it.each([
		"ALL",
		"ALL.Entity.Person",
		"a",
		"_",
		"-",
		"a_b.C9.0",
		"ALL.Entity.Pre-Med",
		"x".repeat(255),
		`${"a.".repeat(127)}b`,
	])("accepts %j", (raw) => {
		const result = nodePathSchema.safeParse(raw);
		expect(result.success).toBe(true);
		expect(result.data).toBe(raw);
	});

	it("trims surrounding whitespace", () => {
		const result = nodePathSchema.safeParse("  ALL.Entity  ");
		expect(result.success).toBe(true);
		expect(result.data).toBe("ALL.Entity");
	});

	it.each([
		"",
		"   ",
		"a.",
		".a",
		"a..b",
		".",
		"a b",
		"ALL.Entity/Person",
		"a.b!",
		"ALL.Café",
		"ALL.Pre–Med",
		"x".repeat(256),
		`${"a.".repeat(127)}bc`,
	])("rejects %j with the node message", (raw) => {
		const result = nodePathSchema.safeParse(raw);
		expect(result.success).toBe(false);
		const messages = result.error?.issues.map((i) => i.message) ?? [];
		expect(messages.length).toBeGreaterThan(0);
		expect(messages.every((m) => m === NODE_MESSAGE)).toBe(true);
	});

	it("checks the length after trimming", () => {
		expect(nodePathSchema.safeParse(` ${"n".repeat(255)} `).success).toBe(
			true,
		);
		expect(nodePathSchema.safeParse("n".repeat(256)).success).toBe(false);
	});
});

// Story 069-analytics-cooccurrence-heatmap-page.
//   criterion 2: a zod schema in `features/analytics/schemas.ts` validates the page inputs: `by` (`type`,
//                `mapping` or `value`), `top` (1 to 200), `min_count` (at least 1) and an optional `type`;
//                each invalid value has an exact message for its inline alert. The UI defaults are by `value`,
//                top "50", min_count "1" and an empty type.
describe("COOCCURRENCE_BY_OPTIONS (story 069, criterion 2)", () => {
	it("lists type, mapping and value in that order", () => {
		expect([...COOCCURRENCE_BY_OPTIONS]).toEqual([
			"type",
			"mapping",
			"value",
		]);
	});
});

describe("annotationCooccurrenceFiltersSchema (story 069, criterion 2)", () => {
	const TOP_MESSAGE = "Top must be a whole number from 1 to 200.";
	const MIN_COUNT_MESSAGE = "Min count must be a whole number of at least 1.";

	const parseCooc = (input: {
		by?: string;
		top?: string;
		min_count?: string;
		type?: string;
	}) =>
		annotationCooccurrenceFiltersSchema.safeParse({
			by: "value",
			top: "50",
			min_count: "1",
			type: "",
			...input,
		});

	const fieldsOf = (result: ReturnType<typeof parseCooc>) =>
		result.error?.issues.map((i) => i.path[0]) ?? [];

	it("has exactly the by, top, min_count and type fields (no node)", () => {
		expect(
			[...Object.keys(annotationCooccurrenceFiltersSchema.shape)].sort(),
		).toEqual(["by", "min_count", "top", "type"]);
	});

	it("parses the UI defaults to by value, top 50, min_count 1 and no type", () => {
		const result = parseCooc({});
		expect(result.success).toBe(true);
		expect(result.data).toEqual({ by: "value", top: 50, min_count: 1 });
		expect(result.data?.type).toBeUndefined();
	});

	describe("by", () => {
		it.each(["type", "mapping", "value"])("accepts %s", (by) => {
			const result = parseCooc({ by });
			expect(result.success).toBe(true);
			expect(result.data?.by).toBe(by);
		});

		it.each(["node", "job_id", "source", "", "VALUE", " value"])(
			"rejects %j",
			(by) => {
				const result = parseCooc({ by });
				expect(result.success).toBe(false);
				expect(fieldsOf(result)).toEqual(["by"]);
			},
		);
	});

	describe("top", () => {
		it.each([
			["1", 1],
			["50", 50],
			["199", 199],
			["200", 200],
		])("accepts %s as the number %d", (raw, expected) => {
			const result = parseCooc({ top: raw });
			expect(result.success).toBe(true);
			expect(result.data?.top).toBe(expected);
		});

		it.each(["0", "201", "-1", "1.5", "1e2", "abc", "", " "])(
			"rejects %j with the exact top message",
			(raw) => {
				const result = parseCooc({ top: raw });
				expect(result.success).toBe(false);
				expect(fieldsOf(result)).toEqual(["top"]);
				expect(result.error?.issues[0]?.message).toBe(TOP_MESSAGE);
			},
		);
	});

	describe("min_count", () => {
		it.each([
			["1", 1],
			["2", 2],
			["1000000", 1000000],
			["9007199254740991", Number.MAX_SAFE_INTEGER],
		])("accepts %s as the number %d", (raw, expected) => {
			const result = parseCooc({ min_count: raw });
			expect(result.success).toBe(true);
			expect(result.data?.min_count).toBe(expected);
		});

		it.each(["0", "-1", "2.5", "1e3", "abc", "", " ", "9007199254740992"])(
			"rejects %j with the exact min count message",
			(raw) => {
				const result = parseCooc({ min_count: raw });
				expect(result.success).toBe(false);
				expect(fieldsOf(result)).toEqual(["min_count"]);
				expect(result.error?.issues[0]?.message).toBe(
					MIN_COUNT_MESSAGE,
				);
			},
		);
	});

	describe("type", () => {
		it("keeps a non-empty type", () => {
			const result = parseCooc({ type: "PERSON" });
			expect(result.success).toBe(true);
			expect(result.data?.type).toBe("PERSON");
		});

		it("trims surrounding whitespace", () => {
			const result = parseCooc({ type: "  PERSON  " });
			expect(result.success).toBe(true);
			expect(result.data?.type).toBe("PERSON");
		});

		it.each(["", "   "])("treats %j as no filter", (type) => {
			const result = parseCooc({ type });
			expect(result.success).toBe(true);
			expect(result.data).toEqual({ by: "value", top: 50, min_count: 1 });
		});
	});

	it("parses all four fields together", () => {
		const result = parseCooc({
			by: "mapping",
			top: "10",
			min_count: "3",
			type: "ORG",
		});
		expect(result.success).toBe(true);
		expect(result.data).toEqual({
			by: "mapping",
			top: 10,
			min_count: 3,
			type: "ORG",
		});
	});

	it("reports top and min_count issues at once", () => {
		const result = parseCooc({ top: "201", min_count: "0" });
		expect(result.success).toBe(false);
		expect(fieldsOf(result).sort()).toEqual(["min_count", "top"]);
	});
});
