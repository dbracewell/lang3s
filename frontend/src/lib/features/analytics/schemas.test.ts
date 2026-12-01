import { describe, expect, it } from "vitest";

import {
	annotationCountsFiltersSchema,
	GROUP_BY_OPTIONS,
	orderGroupBy,
} from "#lib/features/analytics/schemas.ts";

// Story 054-analytics-counts-test-page.
//   criterion 3: the four group_by options are `type`, `mapping`, `value` and `job_id`.
//   criterion 4: a zod schema in `src/lib/features/analytics/schemas.ts` validates the optional `type` filter,
//                the optional `job_id` filter (whole number 1..2147483647) and `limit` (1..1000, default 100).
//   criterion 5: `group_by` values are sent in the fixed order `type`, `mapping`, `value`, `job_id`.

const MAX_JOB_ID = 2147483647;

const parse = (input: { type?: string; job_id?: string; limit?: string }) =>
	annotationCountsFiltersSchema.safeParse({
		type: "",
		job_id: "",
		limit: "100",
		...input,
	});

describe("GROUP_BY_OPTIONS", () => {
	it("lists the four options in the fixed order", () => {
		expect([...GROUP_BY_OPTIONS]).toEqual([
			"type",
			"mapping",
			"value",
			"job_id",
		]);
	});
});

describe("orderGroupBy", () => {
	it("returns a single selection unchanged", () => {
		expect(orderGroupBy(["value"])).toEqual(["value"]);
	});

	it("puts a selection made in reverse order back into the fixed order", () => {
		expect(orderGroupBy(["job_id", "mapping"])).toEqual([
			"mapping",
			"job_id",
		]);
		expect(orderGroupBy(["job_id", "value", "type"])).toEqual([
			"type",
			"value",
			"job_id",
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
		const selected = ["job_id", "type"] as const;
		const copy = [...selected];
		orderGroupBy(selected);
		expect([...selected]).toEqual(copy);
	});

	it("returns an empty list for an empty selection", () => {
		expect(orderGroupBy([])).toEqual([]);
	});
});

describe("annotationCountsFiltersSchema", () => {
	it("accepts the defaults: no type, no job_id, limit 100", () => {
		const result = parse({});
		expect(result.success).toBe(true);
		expect(result.data).toEqual({ limit: 100 });
		expect(result.data?.type).toBeUndefined();
		expect(result.data?.job_id).toBeUndefined();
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

	describe("job_id", () => {
		it("treats an empty job_id as no filter", () => {
			const result = parse({ job_id: "" });
			expect(result.success).toBe(true);
			expect(result.data?.job_id).toBeUndefined();
		});

		it.each([
			["1", 1],
			["42", 42],
			[String(MAX_JOB_ID), MAX_JOB_ID],
		])("accepts %s as the number %d", (raw, expected) => {
			const result = parse({ job_id: raw });
			expect(result.success).toBe(true);
			expect(result.data?.job_id).toBe(expected);
		});

		it.each(["0", "-1", String(MAX_JOB_ID + 1), "1.5", "abc", "1e3x"])(
			"rejects %s",
			(raw) => {
				const result = parse({ job_id: raw });
				expect(result.success).toBe(false);
				expect(
					result.error?.issues.some((i) => i.path[0] === "job_id"),
				).toBe(true);
			},
		);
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

	it("uses the exact job_id message (review T3)", () => {
		const result = parse({ job_id: "0" });
		const issue = result.error?.issues.find((i) => i.path[0] === "job_id");
		expect(issue?.message).toBe(
			"Job ID must be a whole number from 1 to 2147483647.",
		);
	});

	it("uses the exact limit message (review T3)", () => {
		const result = parse({ limit: "1001" });
		const issue = result.error?.issues.find((i) => i.path[0] === "limit");
		expect(issue?.message).toBe(
			"Limit must be a whole number from 1 to 1000.",
		);
	});

	it("reports every invalid field at once", () => {
		const result = parse({ job_id: "0", limit: "1001" });
		expect(result.success).toBe(false);
		const fields = result.error?.issues.map((i) => i.path[0]);
		expect(fields).toContain("job_id");
		expect(fields).toContain("limit");
	});
});
