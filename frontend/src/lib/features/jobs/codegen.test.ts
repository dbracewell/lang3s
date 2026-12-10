import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
	zJob,
	zJobsListJobsQuery,
	zJobsListJobsResponse,
} from "#lib/clients/core/zod.gen.ts";

// Story 095-job-tracker-page, criterion 1: `@hey-api/openapi-ts` is a frontend dev dependency and the generated
// client is regenerated against the story 094 backend, so `jobsListJobs` is paginated (cursor, limit, order_by,
// order, name, status -> {items, total, total_pages, next_cursor, previous_cursor}) and `started_at` /
// `completed_at` are nullable.

const here = dirname(fileURLToPath(import.meta.url));
const packageJsonPath = resolve(here, "../../../../package.json");

function job(overrides: Record<string, unknown> = {}) {
	return {
		id: 7,
		name: "Annotate corpus",
		status: "waiting",
		type_: "annotation",
		user_id: "user-1",
		total: 10,
		completed: 0,
		failed: 0,
		created_at: "2026-12-01T10:00:00Z",
		started_at: null,
		completed_at: null,
		deleting: false,
		...overrides,
	};
}

describe("frontend codegen dependency (criterion 1)", () => {
	it("declares @hey-api/openapi-ts as a devDependency", () => {
		const pkg = JSON.parse(readFileSync(packageJsonPath, "utf8")) as {
			devDependencies?: Record<string, string>;
			dependencies?: Record<string, string>;
		};
		expect(pkg.devDependencies).toHaveProperty("@hey-api/openapi-ts");
		expect(pkg.dependencies ?? {}).not.toHaveProperty(
			"@hey-api/openapi-ts",
		);
	});
});

describe("regenerated job schemas (criterion 1)", () => {
	it("accepts null started_at and completed_at on a Job", () => {
		expect(zJob.safeParse(job()).success).toBe(true);
	});

	it("accepts UTC timestamps ending in Z on a Job", () => {
		const parsed = zJob.safeParse(
			job({
				status: "completed",
				started_at: "2026-12-01T10:00:05Z",
				completed_at: "2026-12-01T10:02:10.123456Z",
			}),
		);
		expect(parsed.success).toBe(true);
	});

	it("parses the paginated GET /job response", () => {
		const body = {
			items: [
				job(),
				job({
					id: 8,
					status: "running",
					started_at: "2026-12-01T10:00:05Z",
				}),
			],
			total: 2,
			total_pages: 1,
			next_cursor: null,
			previous_cursor: null,
		};
		const parsed = zJobsListJobsResponse.safeParse(body);
		expect(parsed.success).toBe(true);
		expect(parsed.data).toMatchObject({
			total: 2,
			total_pages: 1,
			next_cursor: null,
			previous_cursor: null,
		});
		expect(parsed.data?.items).toHaveLength(2);
		expect(parsed.data?.items[0]?.started_at).toBeNull();
	});

	it("parses a middle page with numeric cursors", () => {
		const parsed = zJobsListJobsResponse.safeParse({
			items: [job()],
			total: 45,
			total_pages: 3,
			next_cursor: 3,
			previous_cursor: 1,
		});
		expect(parsed.success).toBe(true);
	});

	it("rejects the old bare-array list response", () => {
		expect(zJobsListJobsResponse.safeParse([job()]).success).toBe(false);
	});

	it("keeps cursor, limit, order_by, order, name and status in the list query", () => {
		const query = {
			cursor: 2,
			limit: 20,
			order_by: "started_at",
			order: "asc",
			name: "corpus",
			status: "running",
		};
		const parsed = zJobsListJobsQuery.safeParse(query);
		expect(parsed.success).toBe(true);
		expect(parsed.data).toMatchObject(query);
	});

	it.each(["id", "name", "status", "started_at", "elapsed", "progress"])(
		"accepts order_by=%s",
		(orderBy) => {
			expect(
				zJobsListJobsQuery.safeParse({ order_by: orderBy }).success,
			).toBe(true);
		},
	);

	it("rejects an unknown order_by, order or status", () => {
		expect(
			zJobsListJobsQuery.safeParse({ order_by: "created_at" }).success,
		).toBe(false);
		expect(zJobsListJobsQuery.safeParse({ order: "up" }).success).toBe(
			false,
		);
		expect(zJobsListJobsQuery.safeParse({ status: "bogus" }).success).toBe(
			false,
		);
	});
});
