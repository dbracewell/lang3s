import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import * as svelteQuery from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
import { ApiClient } from "#lib/clients/core/sdk.gen.ts";
import type { FileFormatInfo } from "#lib/clients/core/types.gen.ts";
import * as zodGen from "#lib/clients/core/zod.gen.ts";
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

// Story 150-file-format-catalog-api, criterion 8: the client is regenerated, so `#lib/clients/core` exposes
// `jobsListFileFormatsOptions`, the `FileFormatInfo` type and `zFileFormat` for `GET /job/annotate/formats`.
// Namespace imports keep a missing generated export a runtime assertion failure rather than a module error.

const FILE_FORMAT_VALUES = [
	"text",
	"markdown",
	"html",
	"csv",
	"tsv",
	"json",
	"file",
	"json_lines",
	"file_lines",
] as const;

type SafeParser = {
	safeParse: (value: unknown) => { success: boolean; data?: unknown };
};

function generatedSchema(name: string): SafeParser {
	const schema = (zodGen as Record<string, unknown>)[name];
	expect(schema, `${name} is generated`).toBeDefined();
	return schema as SafeParser;
}

const csvEntry = {
	format: "csv",
	label: "CSV",
	description:
		"Each row of a comma-separated file becomes one document; choose the column that holds the text.",
	extensions: [".csv", ".tsv"],
	parameters: [
		"encoding",
		"content",
		"title",
		"doc_id",
		"mime_type",
		"metadata",
	],
} satisfies FileFormatInfo;

describe("regenerated file format catalog client (criterion 8)", () => {
	it.each(FILE_FORMAT_VALUES)("zFileFormat accepts %s", (value) => {
		expect(generatedSchema("zFileFormat").safeParse(value).success).toBe(
			true,
		);
	});

	it.each(["pdf", "CSV", "", "jsonl"])("zFileFormat rejects %j", (value) => {
		expect(generatedSchema("zFileFormat").safeParse(value).success).toBe(
			false,
		);
	});

	it("zFileFormatInfo parses a catalog entry", () => {
		const parsed = generatedSchema("zFileFormatInfo").safeParse(csvEntry);
		expect(parsed.success).toBe(true);
		expect(parsed.data).toEqual(csvEntry);
	});

	it("zFileFormatInfo rejects an entry with an unknown format", () => {
		expect(
			generatedSchema("zFileFormatInfo").safeParse({
				...csvEntry,
				format: "pdf",
			}).success,
		).toBe(false);
	});

	it("zJobsListFileFormatsResponse parses the catalog list", () => {
		const parsed = generatedSchema(
			"zJobsListFileFormatsResponse",
		).safeParse([csvEntry, { ...csvEntry, format: "tsv", label: "TSV" }]);
		expect(parsed.success).toBe(true);
	});

	it("exports jobsListFileFormatsOptions as a query options factory", () => {
		const factory = (svelteQuery as Record<string, unknown>)[
			"jobsListFileFormatsOptions"
		];
		expect(typeof factory).toBe("function");
	});
});

// Story 151-annotate-upload-api, criterion 9: the client is regenerated against `POST /job/annotate/upload`, so the
// TanStack module exports `jobsAnnotateUploadMutation` and the `ApiClient` SDK has a `jobsAnnotateUpload` method.
// The barrel does not re-export TanStack modules, so the mutation is read from the generated TanStack file (as for
// `jobsListFileFormatsOptions` above).

describe("regenerated annotate upload client (criterion 9)", () => {
	it("exports jobsAnnotateUploadMutation as a mutation options factory", () => {
		const factory = (svelteQuery as Record<string, unknown>)[
			"jobsAnnotateUploadMutation"
		];
		expect(typeof factory).toBe("function");
	});

	it("adds a jobsAnnotateUpload method to the ApiClient SDK", () => {
		const method = (
			ApiClient.prototype as unknown as Record<string, unknown>
		)["jobsAnnotateUpload"];
		expect(typeof method).toBe("function");
	});
});
