import { describe, expect, it } from "vitest";

import {
	annotationCooccurrenceFiltersSchema,
	annotationCountsFiltersSchema,
	COOCCURRENCE_BY_OPTIONS,
	GROUP_BY_OPTIONS,
	MAX_GROUP_BY,
	orderGroupBy,
} from "#lib/features/analytics/schemas.ts";

// Story 054-analytics-counts-test-page.
//   criterion 3: the group_by options are `type`, `mapping` and `value`.
//   criterion 4: a zod schema in `src/lib/features/analytics/schemas.ts` validates the optional `type` filter
//                and `limit` (1..1000, default 100).
//   criterion 5: `group_by` values are sent in the fixed order `type`, `mapping`, `value`.
// Story 057-analytics-drop-job-id, criterion 4: `job_id` is offered neither as a group_by option nor as a filter.
// Story 067-analytics-counts-page-ontology.
//   criterion 1: `node` is a new group_by option, placed last in the API's fixed order; `source` is not offered;
//                at most three options (MAX_GROUP_BY) still applies.
//   criterion 2: the optional `node` filter follows the API path rule (labels of letters, digits and `_`
//                separated by `.`, at most 255 characters); empty or whitespace-only means no filter.
//   criterion 3: the optional `depth` filter is a whole number from 1 to 10.
//   criterion 4: both fields are validated by `annotationCountsFiltersSchema`, with exact messages.
// Review-driven edge cases (Phase 5): T6 non-ASCII letters (for example "ALL.Café", "ÄLL") are rejected with the
// node message, matching the API's ASCII-only path rule (criterion 2).
// Story 070-analytics-node-filter-hyphen-labels: the node path labels may also contain `-` (criterion 1), the
// frontend follows the API rule, and the node message names `-`. Empty labels and any other character are still
// rejected (criterion 3).

const NODE_MESSAGE =
	"Node must be labels of letters, digits, _ and - separated by ., at most 255 characters.";
const DEPTH_MESSAGE = "Depth must be a whole number from 1 to 10.";

const parse = (input: {
	type?: string;
	job_id?: string;
	limit?: string;
	node?: string;
	depth?: string;
}) =>
	annotationCountsFiltersSchema.safeParse({
		type: "",
		limit: "100",
		node: "",
		depth: "",
		...input,
	});

const issuesFor = (result: ReturnType<typeof parse>, field: string) =>
	result.error?.issues.filter((i) => i.path[0] === field) ?? [];

describe("GROUP_BY_OPTIONS", () => {
	it("lists the four options in the fixed order with node last, without job_id or source (stories 057, 067)", () => {
		expect([...GROUP_BY_OPTIONS]).toEqual([
			"type",
			"mapping",
			"value",
			"node",
		]);
		expect(GROUP_BY_OPTIONS).not.toContain("job_id");
		expect(GROUP_BY_OPTIONS).not.toContain("source");
	});

	it("still allows at most three group_by options (story 067)", () => {
		expect(MAX_GROUP_BY).toBe(3);
	});
});

describe("orderGroupBy", () => {
	it("returns a single selection unchanged", () => {
		expect(orderGroupBy(["value"])).toEqual(["value"]);
	});

	it("puts a selection made in reverse order back into the fixed order", () => {
		expect(orderGroupBy(["value", "mapping"])).toEqual([
			"mapping",
			"value",
		]);
		expect(orderGroupBy(["value", "mapping", "type"])).toEqual([
			"type",
			"mapping",
			"value",
		]);
	});

	it("keeps an already ordered selection", () => {
		expect(orderGroupBy(["type", "mapping", "value"])).toEqual([
			"type",
			"mapping",
			"value",
		]);
	});

	it("drops duplicates", () => {
		expect(orderGroupBy(["value", "type", "value", "type"])).toEqual([
			"type",
			"value",
		]);
	});

	it("does not mutate its input", () => {
		const selected = ["value", "type"] as const;
		const copy = [...selected];
		orderGroupBy(selected);
		expect([...selected]).toEqual(copy);
	});

	it("returns an empty list for an empty selection", () => {
		expect(orderGroupBy([])).toEqual([]);
	});

	it("places node after type, mapping and value (story 067)", () => {
		expect(orderGroupBy(["node", "type"])).toEqual(["type", "node"]);
		expect(orderGroupBy(["node", "value", "mapping"])).toEqual([
			"mapping",
			"value",
			"node",
		]);
		expect(orderGroupBy(["node"])).toEqual(["node"]);
	});
});

describe("annotationCountsFiltersSchema", () => {
	it("accepts the defaults: no type, limit 100", () => {
		const result = parse({});
		expect(result.success).toBe(true);
		expect(result.data).toEqual({ limit: 100 });
		expect(result.data?.type).toBeUndefined();
	});

	describe("job_id (story 057)", () => {
		it("has only the type, limit, node and depth fields (story 067 adds node and depth)", () => {
			expect(
				[...Object.keys(annotationCountsFiltersSchema.shape)].sort(),
			).toEqual(["depth", "limit", "node", "type"]);
		});

		it.each(["42", "1", "0", "abc"])(
			"ignores a job_id of %j: no job_id in the output and no job_id issue",
			(raw) => {
				const result = parse({ job_id: raw });
				expect(result.success).toBe(true);
				expect(result.data).toEqual({ limit: 100 });
				expect(Object.keys(result.data ?? {})).not.toContain("job_id");
			},
		);
	});

	describe("type", () => {
		it("keeps a non-empty type", () => {
			const result = parse({ type: "PERSON" });
			expect(result.success).toBe(true);
			expect(result.data?.type).toBe("PERSON");
		});

		it("treats an empty type as no filter", () => {
			const result = parse({ type: "" });
			expect(result.success).toBe(true);
			expect(result.data?.type).toBeUndefined();
		});

		it("treats a whitespace-only type as no filter", () => {
			const result = parse({ type: "   " });
			expect(result.success).toBe(true);
			expect(result.data?.type).toBeUndefined();
		});
	});

	describe("limit", () => {
		it.each([
			["1", 1],
			["100", 100],
			["1000", 1000],
		])("accepts %s as the number %d", (raw, expected) => {
			const result = parse({ limit: raw });
			expect(result.success).toBe(true);
			expect(result.data?.limit).toBe(expected);
		});

		it.each(["0", "-5", "1001", "2.5", "abc", ""])("rejects %j", (raw) => {
			const result = parse({ limit: raw });
			expect(result.success).toBe(false);
			expect(
				result.error?.issues.some((i) => i.path[0] === "limit"),
			).toBe(true);
		});
	});

	it("uses the exact limit message (review T3)", () => {
		const result = parse({ limit: "1001" });
		const issue = result.error?.issues.find((i) => i.path[0] === "limit");
		expect(issue?.message).toBe(
			"Limit must be a whole number from 1 to 1000.",
		);
	});

	it("reports only limit when an old job_id value is also passed (story 057)", () => {
		const result = parse({ job_id: "0", limit: "1001" });
		expect(result.success).toBe(false);
		const fields = result.error?.issues.map((i) => i.path[0]);
		expect(fields).toEqual(["limit"]);
	});

	describe("node (story 067, criteria 2 and 4)", () => {
		it.each(["", "   ", "\t \n"])("treats %j as no node filter", (raw) => {
			const result = parse({ node: raw });
			expect(result.success).toBe(true);
			expect(result.data?.node).toBeUndefined();
		});

		it.each([
			"ALL",
			"ALL.Entity.Person",
			"a",
			"_",
			"a_b.C9.0",
			"x".repeat(255),
			`${"a.".repeat(127)}b`,
		])("accepts the path %j", (raw) => {
			const result = parse({ node: raw });
			expect(result.success).toBe(true);
			expect(result.data?.node).toBe(raw);
		});

		it("trims surrounding whitespace from a valid path", () => {
			const result = parse({ node: "  ALL.Entity  " });
			expect(result.success).toBe(true);
			expect(result.data?.node).toBe("ALL.Entity");
		});

		it.each([
			"a.",
			".a",
			"a..b",
			".",
			"a b",
			"ALL.Entity/Person",
			"a.b!",
			"x".repeat(256),
			`${"a.".repeat(127)}bc`,
		])("rejects %j with the node message", (raw) => {
			const result = parse({ node: raw });
			expect(result.success).toBe(false);
			const issues = issuesFor(result, "node");
			expect(issues.length).toBeGreaterThan(0);
			expect(issues.every((i) => i.message === NODE_MESSAGE)).toBe(true);
		});

		it.each(["ALL.Café", "ÄLL", "ALL.Ñame"])(
			"rejects the non-ASCII path %j with the node message (review T6)",
			(raw) => {
				const result = parse({ node: raw });
				expect(result.success).toBe(false);
				const issues = issuesFor(result, "node");
				expect(issues.length).toBeGreaterThan(0);
				expect(issues.every((i) => i.message === NODE_MESSAGE)).toBe(
					true,
				);
			},
		);

		it.each([
			"ALL.Entity.Pre-Med",
			"ALL.Entity.Pre-Med.Resident",
			"a-b",
			"-",
			"-a",
			"a-",
			"--",
			"a-b_c-1",
			"ALL.-.-",
			`${"A-".repeat(127)}A`,
		])("accepts the hyphenated path %j (story 070, criterion 1)", (raw) => {
			const result = parse({ node: raw });
			expect(result.success).toBe(true);
			expect(result.data?.node).toBe(raw);
		});

		it.each([
			"Pre-Med.",
			".Pre-Med",
			"ALL..Pre-Med",
			"-.",
			".-",
			"ALL.Pre Med",
			"ALL.Pre-Med*",
			"ALL.Pre-Med|x",
			"ALL.Pre-Med;",
			"ALL.Pre-Med'",
			"ALL.Pré-Med",
			"ALL.Pre\u2013Med",
			"A-".repeat(128),
		])(
			"still rejects %j with the node message (story 070, criterion 3)",
			(raw) => {
				const result = parse({ node: raw });
				expect(result.success).toBe(false);
				const issues = issuesFor(result, "node");
				expect(issues.length).toBeGreaterThan(0);
				expect(issues.every((i) => i.message === NODE_MESSAGE)).toBe(
					true,
				);
			},
		);

		it("trims surrounding whitespace from a hyphenated path (story 070)", () => {
			const result = parse({ node: "  ALL.Entity.Pre-Med  " });
			expect(result.success).toBe(true);
			expect(result.data?.node).toBe("ALL.Entity.Pre-Med");
		});

		it("accepts a 255-character path and rejects a 256-character one", () => {
			expect(parse({ node: "n".repeat(255) }).success).toBe(true);
			expect(parse({ node: "n".repeat(256) }).success).toBe(false);
		});

		it("reports only node when only node is invalid", () => {
			const result = parse({ node: "a..b" });
			expect(result.error?.issues.map((i) => i.path[0])).toEqual([
				"node",
			]);
		});
	});

	describe("depth (story 067, criteria 3 and 4)", () => {
		it("treats an empty depth as no depth", () => {
			const result = parse({ depth: "" });
			expect(result.success).toBe(true);
			expect(result.data?.depth).toBeUndefined();
		});

		it.each([
			["1", 1],
			["5", 5],
			["10", 10],
		])("accepts %s as the number %d", (raw, expected) => {
			const result = parse({ depth: raw });
			expect(result.success).toBe(true);
			expect(result.data?.depth).toBe(expected);
		});

		it.each(["0", "11", "1.5", "-1", "abc", "1e1", "100"])(
			"rejects %j with the depth message",
			(raw) => {
				const result = parse({ depth: raw });
				expect(result.success).toBe(false);
				const issues = issuesFor(result, "depth");
				expect(issues.length).toBeGreaterThan(0);
				expect(issues.every((i) => i.message === DEPTH_MESSAGE)).toBe(
					true,
				);
			},
		);

		it("reports only depth when only depth is invalid", () => {
			const result = parse({ depth: "11" });
			expect(result.error?.issues.map((i) => i.path[0])).toEqual([
				"depth",
			]);
		});
	});

	it("parses all four fields together (story 067)", () => {
		const result = parse({
			type: "PERSON",
			limit: "20",
			node: "ALL.Entity",
			depth: "2",
		});
		expect(result.success).toBe(true);
		expect(result.data).toEqual({
			type: "PERSON",
			limit: 20,
			node: "ALL.Entity",
			depth: 2,
		});
	});

	it("reports node, depth and limit issues at once (story 067)", () => {
		const result = parse({ node: "a..b", depth: "0", limit: "0" });
		expect(result.success).toBe(false);
		const fields = new Set(result.error?.issues.map((i) => i.path[0]));
		expect(fields).toEqual(new Set(["limit", "node", "depth"]));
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
