import { describe, expect, it } from "vitest";

import {
	annotationCountsFiltersSchema,
	GROUP_BY_OPTIONS,
	orderGroupBy,
} from "#lib/features/analytics/schemas.ts";

// Story 054-analytics-counts-test-page.
//   criterion 3: the group_by options are `type`, `mapping` and `value`.
//   criterion 4: a zod schema in `src/lib/features/analytics/schemas.ts` validates the optional `type` filter
//                and `limit` (1..1000, default 100).
//   criterion 5: `group_by` values are sent in the fixed order `type`, `mapping`, `value`.
// Story 057-analytics-drop-job-id, criterion 4: `job_id` is offered neither as a group_by option nor as a filter.

const parse = (input: { type?: string; job_id?: string; limit?: string }) =>
	annotationCountsFiltersSchema.safeParse({
		type: "",
		limit: "100",
		...input,
	});

describe("GROUP_BY_OPTIONS", () => {
	it("lists the three options in the fixed order, without job_id (story 057)", () => {
		expect([...GROUP_BY_OPTIONS]).toEqual(["type", "mapping", "value"]);
		expect(GROUP_BY_OPTIONS).not.toContain("job_id");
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
});

describe("annotationCountsFiltersSchema", () => {
	it("accepts the defaults: no type, limit 100", () => {
		const result = parse({});
		expect(result.success).toBe(true);
		expect(result.data).toEqual({ limit: 100 });
		expect(result.data?.type).toBeUndefined();
	});

	describe("job_id (story 057)", () => {
		it("has only the type and limit fields", () => {
			expect(Object.keys(annotationCountsFiltersSchema.shape)).toEqual([
				"type",
				"limit",
			]);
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
});
