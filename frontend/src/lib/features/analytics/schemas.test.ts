import { describe, expect, it } from "vitest";

import type { GlobalMetadataBySource } from "#lib/clients/core/types.gen.ts";
import * as schemas from "#lib/features/analytics/schemas.ts";
import {
	CATEGORY_SHOWS,
	CATEGORY_UNITS,
	COUNTS_CATEGORIES,
	DEFAULT_SHOWS,
	fallbackSharedUnit,
	fallbackUnit,
	MAX_NODES,
	metadataKeyNames,
	metadataSourceFor,
	minCountSchema,
	nodePathSchema,
	sharedUnits,
	UNIT_OPTIONS,
} from "#lib/features/analytics/schemas.ts";

// Story 079-analytics-counts-page-categories (pure helpers behind the counts page; the browser tests in
// `components/counts-explorer.svelte.test.ts` cover the page itself).
//   criterion 1: the old group_by / Depth / type helpers (`annotationCountsFiltersSchema`, `GROUP_BY_OPTIONS`,
//                `orderGroupBy`, `MAX_GROUP_BY`) are removed with the controls they served.
//   criterion 2: `COUNTS_CATEGORIES` (Ontology nodes, Annotation metadata, Sentence metadata, Document metadata;
//                Topics added by story 084), `UNIT_OPTIONS` (Mentions, Sentences, Documents), `CATEGORY_UNITS` (story 074 table:
//                node and annotation_metadata allow every unit, sentence_metadata allows sentence and document,
//                document_metadata allows document only) and `fallbackUnit` (keep an allowed unit, else the
//                finest allowed one).
//   criterion 3: `metadataSourceFor` maps a metadata category to its `metadataGetBySource` source, and
//                `metadataKeyNames` lists that source's registered names (sorted, de-duplicated). `nodePathSchema`
//                validates one node path with the API rule (labels of letters, digits, `_` and `-` separated by
//                `.`, trimmed, at most 255 characters) and the existing node message; `MAX_NODES` is the API's cap
//                of 50 paths per request.
// Story 084-analytics-pages-topic-category (updates the story 079 "no topic" assertions):
//   criterion 1: `COUNTS_CATEGORIES` gains Topics (`topic`) as its last entry.
//   criterion 2: `CATEGORY_UNITS.topic` is sentence and document, so `fallbackUnit` moves Mentions to Sentences;
//                topics have no metadata source and no key names.
//   criterion 3: `sharedUnits` / `fallbackSharedUnit` treat topics with the shared-unit rule (topic x
//                document_metadata leaves only documents).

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

describe("COUNTS_CATEGORIES (story 079, criterion 2; story 084, criterion 1)", () => {
	it("lists the five categories in order with their labels, Topics last", () => {
		expect(COUNTS_CATEGORIES.map((c) => ({ ...c }))).toEqual([
			{ value: "node", label: "Ontology nodes" },
			{ value: "annotation_metadata", label: "Annotation metadata" },
			{ value: "sentence_metadata", label: "Sentence metadata" },
			{ value: "document_metadata", label: "Document metadata" },
			{ value: "topic", label: "Topics" },
		]);
	});

	it("offers topics after ontology nodes and every metadata category (story 084, criterion 1)", () => {
		const values: string[] = COUNTS_CATEGORIES.map((c) => c.value);
		expect(values).toContain("topic");
		expect(values.indexOf("topic")).toBe(values.length - 1);
		expect(values.filter((v) => v === "topic")).toHaveLength(1);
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
			topic: ["sentence", "document"],
		});
	});

	it("allows only sentences and documents for topics (story 084, criterion 2)", () => {
		expect([...CATEGORY_UNITS["topic" as Category]]).toEqual([
			"sentence",
			"document",
		]);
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

	it.each([
		["topic", "sentence", "sentence"],
		["topic", "document", "document"],
	] as const)(
		"keeps the allowed unit for topics: %s with %s gives %s (story 084, criterion 2)",
		(c, u, want) => {
			expect(fallbackUnit(c as Category, u as Unit)).toBe(want);
		},
	);

	it("falls back from mentions to sentences for topics (story 084, criterion 2)", () => {
		expect(fallbackUnit("topic" as Category, "mention")).toBe("sentence");
	});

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

	it("has no source for topics (story 084, criterion 2)", () => {
		expect(metadataSourceFor("topic" as Category)).toBeUndefined();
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

	it("lists nothing for topics (story 084, criterion 2)", () => {
		expect(metadataKeyNames(bySource, "topic" as Category)).toEqual([]);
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

// Story 080-analytics-cooccurrence-page-two-axis.
//   criterion 1: the `by`, `top` and `type` fields are removed, so the story 069 helpers
//                (`annotationCooccurrenceFiltersSchema`, `COOCCURRENCE_BY_OPTIONS`) are no longer exported.
//   criterion 2: one Unit select offers only the units both axis categories allow. `sharedUnits(a, b)` lists the
//                units both `CATEGORY_UNITS[a]` and `CATEGORY_UNITS[b]` contain, finest first (in `UNIT_OPTIONS`
//                order), whatever the argument order. `fallbackSharedUnit(a, b, unit)` keeps `unit` when both allow
//                it and otherwise returns the finest shared unit.
// Review items (approved by the human after Phase 4):
//   C1/T1: `minCountSchema` takes the Minimum count field's string and returns a number. It accepts whole numbers
//          from 1 up to Number.MAX_SAFE_INTEGER and rejects anything else (0, negatives, decimals, exponent
//          notation, letters, blank, values above MAX_SAFE_INTEGER, and digit strings that would become Infinity)
//          with "Minimum count must be a whole number of at least 1."
describe("removed co-occurrence helpers (story 080, criterion 1)", () => {
	it.each(["annotationCooccurrenceFiltersSchema", "COOCCURRENCE_BY_OPTIONS"])(
		"no longer exports %s",
		(name) => {
			expect(schemas).not.toHaveProperty(name);
		},
	);
});

const UNIT_ORDER = UNIT_OPTIONS.map((u) => u.value);
const CATEGORY_VALUES = COUNTS_CATEGORIES.map((c) => c.value);
const PAIRS = CATEGORY_VALUES.flatMap((a) =>
	CATEGORY_VALUES.map((b) => [a, b] as const),
);

describe("sharedUnits (story 080, criterion 2)", () => {
	it.each([
		["node", "node", ["mention", "sentence", "document"]],
		["node", "annotation_metadata", ["mention", "sentence", "document"]],
		[
			"annotation_metadata",
			"annotation_metadata",
			["mention", "sentence", "document"],
		],
		["node", "sentence_metadata", ["sentence", "document"]],
		["sentence_metadata", "node", ["sentence", "document"]],
		["annotation_metadata", "sentence_metadata", ["sentence", "document"]],
		["sentence_metadata", "sentence_metadata", ["sentence", "document"]],
		["node", "document_metadata", ["document"]],
		["document_metadata", "node", ["document"]],
		["annotation_metadata", "document_metadata", ["document"]],
		["sentence_metadata", "document_metadata", ["document"]],
		["document_metadata", "sentence_metadata", ["document"]],
		["document_metadata", "document_metadata", ["document"]],
	] as const)("%s with %s share %j", (a, b, want) => {
		expect([...sharedUnits(a as Category, b as Category)]).toEqual([
			...want,
		]);
	});

	it.each([
		["topic", "topic", ["sentence", "document"]],
		["topic", "node", ["sentence", "document"]],
		["node", "topic", ["sentence", "document"]],
		["topic", "annotation_metadata", ["sentence", "document"]],
		["topic", "sentence_metadata", ["sentence", "document"]],
		["topic", "document_metadata", ["document"]],
		["document_metadata", "topic", ["document"]],
	] as const)(
		"%s with %s share %j (story 084, criteria 2 and 3)",
		(a, b, want) => {
			expect([...sharedUnits(a as Category, b as Category)]).toEqual([
				...want,
			]);
		},
	);

	it("covers topics in the every-pair checks (story 084)", () => {
		expect(CATEGORY_VALUES).toContain("topic");
	});

	it("is the intersection of both categories' units for every pair", () => {
		for (const [a, b] of PAIRS) {
			const want = UNIT_ORDER.filter(
				(u) =>
					CATEGORY_UNITS[a].includes(u) &&
					CATEGORY_UNITS[b].includes(u),
			);
			expect([...sharedUnits(a, b)], `${a} x ${b}`).toEqual(want);
		}
	});

	it("does not depend on the argument order", () => {
		for (const [a, b] of PAIRS) {
			expect([...sharedUnits(a, b)]).toEqual([...sharedUnits(b, a)]);
		}
	});

	it("lists units finest first, in UNIT_OPTIONS order", () => {
		for (const [a, b] of PAIRS) {
			const units = [...sharedUnits(a, b)];
			const positions = units.map((u) => UNIT_ORDER.indexOf(u));
			expect(positions).toEqual([...positions].sort((x, y) => x - y));
			expect(new Set(units).size).toBe(units.length);
		}
	});

	it("is never empty, because every category allows documents", () => {
		for (const [a, b] of PAIRS) {
			expect(sharedUnits(a, b)).toContain("document");
		}
	});

	it("equals the category's own units when both axes use the same category", () => {
		for (const category of CATEGORY_VALUES) {
			expect([...sharedUnits(category, category)]).toEqual([
				...CATEGORY_UNITS[category],
			]);
		}
	});
});

describe("fallbackSharedUnit (story 080, criterion 2)", () => {
	it.each([
		["node", "node", "mention", "mention"],
		["node", "node", "sentence", "sentence"],
		["node", "node", "document", "document"],
		["node", "annotation_metadata", "mention", "mention"],
		["node", "sentence_metadata", "sentence", "sentence"],
		["sentence_metadata", "node", "document", "document"],
		["document_metadata", "node", "document", "document"],
	] as const)(
		"keeps a shared unit: %s with %s and %s gives %s",
		(a, b, unit, want) => {
			expect(
				fallbackSharedUnit(a as Category, b as Category, unit as Unit),
			).toBe(want);
		},
	);

	it.each([
		["node", "sentence_metadata", "mention", "sentence"],
		["sentence_metadata", "node", "mention", "sentence"],
		["annotation_metadata", "sentence_metadata", "mention", "sentence"],
		["node", "document_metadata", "mention", "document"],
		["node", "document_metadata", "sentence", "document"],
		["document_metadata", "annotation_metadata", "sentence", "document"],
		["sentence_metadata", "document_metadata", "sentence", "document"],
		["document_metadata", "sentence_metadata", "mention", "document"],
	] as const)(
		"picks the finest shared unit: %s with %s and %s gives %s",
		(a, b, unit, want) => {
			expect(
				fallbackSharedUnit(a as Category, b as Category, unit as Unit),
			).toBe(want);
		},
	);

	it.each([
		["topic", "node", "sentence", "sentence"],
		["topic", "node", "document", "document"],
		["node", "topic", "mention", "sentence"],
		["topic", "topic", "mention", "sentence"],
		["topic", "annotation_metadata", "mention", "sentence"],
		["topic", "document_metadata", "mention", "document"],
		["topic", "document_metadata", "sentence", "document"],
		["document_metadata", "topic", "sentence", "document"],
	] as const)(
		"handles topics: %s with %s and %s gives %s (story 084, criteria 2 and 3)",
		(a, b, unit, want) => {
			expect(
				fallbackSharedUnit(a as Category, b as Category, unit as Unit),
			).toBe(want);
		},
	);

	it("always returns a unit both categories allow, keeping it when possible", () => {
		for (const [a, b] of PAIRS) {
			for (const unit of UNIT_ORDER) {
				const shared = sharedUnits(a, b);
				const result = fallbackSharedUnit(a, b, unit);
				expect(CATEGORY_UNITS[a]).toContain(result);
				expect(CATEGORY_UNITS[b]).toContain(result);
				expect(result).toBe(shared.includes(unit) ? unit : shared[0]);
			}
		}
	});
});

const MIN_COUNT_MESSAGE = "Minimum count must be a whole number of at least 1.";

describe("minCountSchema (story 080, review C1/T1)", () => {
	it.each([
		["1", 1],
		["2", 2],
		["1000000", 1_000_000],
		["9007199254740991", Number.MAX_SAFE_INTEGER],
	])("accepts %s as %d", (input, want) => {
		const result = minCountSchema.safeParse(input);
		expect(result.success).toBe(true);
		expect(result.data).toBe(want);
	});

	it.each([
		["zero", "0"],
		["a negative number", "-1"],
		["a decimal", "1.5"],
		["exponent notation", "1e3"],
		["letters", "abc"],
		["an empty string", ""],
		["a blank string", " "],
		["a value above MAX_SAFE_INTEGER", "9007199254740992"],
		["a value that would become Infinity", "1" + "0".repeat(309)],
	])("rejects %s with the minimum count message", (_name, input) => {
		const result = minCountSchema.safeParse(input);
		expect(result.success).toBe(false);
		expect(result.error?.issues.map((issue) => issue.message)).toEqual([
			MIN_COUNT_MESSAGE,
		]);
	});
});

// Story 086-analytics-show-item-parts (pure option lists behind the Show selects; the browser tests in
// `components/counts-explorer.svelte.test.ts` and `components/cooccurrence-explorer.svelte.test.ts` cover the pages).
//   criterion 5: `CATEGORY_SHOWS` offers Node, Node:Content and Content for Ontology nodes; Key, Value and Key:Value
//                for each metadata category; and nothing for Topics. `DEFAULT_SHOWS` is the API default of each
//                category (criteria 1-3): node -> node, metadata -> value, topic -> name.
describe("CATEGORY_SHOWS (story 086, criterion 5)", () => {
	const NODE_SHOWS = [
		{ value: "node", label: "Node" },
		{ value: "node_content", label: "Node:Content" },
		{ value: "content", label: "Content" },
	];
	const METADATA_SHOWS = [
		{ value: "key", label: "Key" },
		{ value: "value", label: "Value" },
		{ value: "key_value", label: "Key:Value" },
	];
	const plain = (options: readonly { value: string; label: string }[]) =>
		options.map((option) => ({ ...option }));

	it("offers Node, Node:Content and Content, in that order, for Ontology nodes", () => {
		expect(plain(CATEGORY_SHOWS.node)).toEqual(NODE_SHOWS);
	});

	it.each(["annotation_metadata", "sentence_metadata", "document_metadata"])(
		"offers Key, Value and Key:Value, in that order, for %s",
		(category) => {
			expect(plain(CATEGORY_SHOWS[category as Category])).toEqual(
				METADATA_SHOWS,
			);
		},
	);

	it("offers no Show options for Topics", () => {
		expect(plain(CATEGORY_SHOWS.topic)).toEqual([]);
	});

	it("has an entry for every category and nothing else", () => {
		expect(Object.keys(CATEGORY_SHOWS).sort()).toEqual(
			COUNTS_CATEGORIES.map((c) => c.value).sort(),
		);
	});

	it("includes each category's default among its options, except Topics", () => {
		for (const { value } of COUNTS_CATEGORIES) {
			const options = CATEGORY_SHOWS[value].map((option) => option.value);
			if (value === "topic") {
				expect(options).not.toContain(DEFAULT_SHOWS[value]);
			} else {
				expect(options).toContain(DEFAULT_SHOWS[value]);
			}
		}
	});
});

describe("DEFAULT_SHOWS (story 086, criteria 1-3 and 5)", () => {
	it("is node for Ontology nodes, value for metadata and name for Topics", () => {
		expect({ ...DEFAULT_SHOWS }).toEqual({
			node: "node",
			annotation_metadata: "value",
			sentence_metadata: "value",
			document_metadata: "value",
			topic: "name",
		});
	});

	it("is name for Topics", () => {
		expect(DEFAULT_SHOWS.topic).toBe("name");
	});

	it("has an entry for every category and nothing else", () => {
		expect(Object.keys(DEFAULT_SHOWS).sort()).toEqual(
			COUNTS_CATEGORIES.map((c) => c.value).sort(),
		);
	});
});
