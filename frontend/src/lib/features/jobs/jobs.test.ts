import { describe, expect, it } from "vitest";
import type { Job } from "#lib/clients/core/types.gen.ts";
import type { EventPayloadMap } from "#lib/features/common/events/index.ts";
import {
	formatDuration,
	formatTimestamp,
	isJobActive,
	JOB_STATUS_COLORS,
	jobElapsedMs,
	jobProgress,
	parseTimestamp,
	patchJobPage,
} from "./jobs.ts";
import {
	JobFiltersSchema,
	JobPageParamSchema,
	JobSortKeySchema,
	MAX_JOB_PAGE,
	SortDirectionSchema,
} from "./schemas.ts";

// Story 095-job-tracker-page.
//   criterion 3: sort keys, sort direction and the filter dialog values are validated (schemas.ts).
//   criterion 4: status colours are distinct per status, Start Time is shown in the user's local time zone
//                (timestamps without an offset are read as UTC), Elapsed and Progress are derived from the job.
//   criterion 6: a `job:update` payload patches the matching row on the current page; a new, deleted or
//                filtered-out job returns null so the caller refetches.

const STATUSES = [
	"waiting",
	"running",
	"completed",
	"cancelled",
	"failed",
] as const;

const T0 = Date.UTC(2026, 11, 1, 10, 0, 0);

function job(overrides: Partial<Job> = {}): Job {
	return {
		id: 1,
		name: "Annotate corpus",
		status: "running",
		type_: "annotation",
		user_id: "user-1",
		total: 10,
		completed: 4,
		failed: 1,
		created_at: "2026-12-01T09:59:00Z",
		started_at: "2026-12-01T10:00:00Z",
		completed_at: null,
		deleting: false,
		...overrides,
	} as Job;
}

function payload(
	overrides: Partial<EventPayloadMap["job:update"]> = {},
): EventPayloadMap["job:update"] {
	return {
		id: 1,
		name: "Annotate corpus",
		status: "running",
		type_: "annotation",
		user_id: "user-1",
		total: 10,
		completed: 8,
		failed: 1,
		created_at: "2026-12-01T09:59:00Z",
		started_at: "2026-12-01T10:00:00Z",
		completed_at: null,
		...overrides,
	};
}

describe("parseTimestamp (criterion 4)", () => {
	it("parses UTC timestamps ending in Z to epoch milliseconds", () => {
		expect(parseTimestamp("2026-12-01T10:00:00Z")).toBe(T0);
	});

	it("reads timestamps without an offset as UTC", () => {
		expect(parseTimestamp("2026-12-01T10:00:00")).toBe(T0);
	});

	it("honours an explicit offset", () => {
		expect(parseTimestamp("2026-12-01T19:00:00+09:00")).toBe(T0);
	});

	it("honours an explicit offset without a colon", () => {
		expect(parseTimestamp("2026-12-08T21:00:00+0900")).toBe(
			Date.UTC(2026, 11, 8, 12),
		);
	});

	it("keeps fractional seconds", () => {
		expect(parseTimestamp("2026-12-01T10:00:00.250Z")).toBe(T0 + 250);
		expect(parseTimestamp("2026-12-01T10:00:00.250")).toBe(T0 + 250);
	});

	it.each([null, undefined, "", "not a date"])(
		"returns null for %j",
		(value) => {
			expect(parseTimestamp(value)).toBeNull();
		},
	);
});

describe("formatTimestamp (criterion 4)", () => {
	const options: Intl.DateTimeFormatOptions = {
		dateStyle: "medium",
		timeStyle: "medium",
	};
	const utc = new Intl.DateTimeFormat("en-US", {
		...options,
		timeZone: "UTC",
	});
	const tokyo = new Intl.DateTimeFormat("en-US", {
		...options,
		timeZone: "Asia/Tokyo",
	});

	it("formats with the given formatter's time zone (UTC)", () => {
		const text = formatTimestamp("2026-12-01T10:00:00Z", utc);
		expect(text).toBe(utc.format(new Date(T0)));
		expect(text).toMatch(/10:00:00\sAM/);
		expect(text).toContain("Dec 1, 2026");
	});

	it("renders the same instant in another local time zone (Asia/Tokyo)", () => {
		const text = formatTimestamp("2026-12-01T10:00:00Z", tokyo);
		expect(text).toBe(tokyo.format(new Date(T0)));
		expect(text).toMatch(/7:00:00\sPM/);
	});

	it("crosses the date line when the local zone is ahead", () => {
		const text = formatTimestamp("2026-12-01T20:00:00Z", tokyo);
		expect(text).toContain("Dec 2, 2026");
		expect(text).toMatch(/5:00:00\sAM/);
	});

	it("treats a timestamp without an offset as UTC before converting", () => {
		expect(formatTimestamp("2026-12-01T10:00:00", tokyo)).toBe(
			formatTimestamp("2026-12-01T10:00:00Z", tokyo),
		);
		expect(formatTimestamp("2026-12-01T10:00:00", tokyo)).toMatch(
			/7:00:00\sPM/,
		);
	});

	it("defaults to the user's locale and time zone with medium date and time styles", () => {
		const expected = new Intl.DateTimeFormat(undefined, options).format(
			new Date(T0),
		);
		expect(formatTimestamp("2026-12-01T10:00:00Z")).toBe(expected);
	});

	it.each([null, undefined, "", "garbage"])(
		"returns an em dash for %j",
		(value) => {
			expect(formatTimestamp(value, utc)).toBe("—");
		},
	);
});

describe("isJobActive", () => {
	it.each([
		["waiting", true],
		["running", true],
		["completed", false],
		["cancelled", false],
		["failed", false],
	] as const)("%s -> %s", (status, active) => {
		expect(isJobActive(job({ status }))).toBe(active);
	});
});

describe("jobElapsedMs (criterion 4)", () => {
	it("is null when the job never started", () => {
		expect(
			jobElapsedMs(job({ status: "waiting", started_at: null }), T0),
		).toBeNull();
		expect(
			jobElapsedMs(job({ status: "running", started_at: null }), T0),
		).toBeNull();
	});

	it("measures to completed_at when the job finished", () => {
		const finished = job({
			status: "completed",
			started_at: "2026-12-01T10:00:00Z",
			completed_at: "2026-12-01T10:02:05Z",
		});
		expect(jobElapsedMs(finished, T0 + 999_999)).toBe(125_000);
	});

	it("measures to now for running jobs", () => {
		expect(jobElapsedMs(job({ status: "running" }), T0 + 45_000)).toBe(
			45_000,
		);
	});

	it("measures to now for waiting jobs that have started", () => {
		expect(jobElapsedMs(job({ status: "waiting" }), T0 + 3_000)).toBe(
			3_000,
		);
	});

	it.each(["completed", "cancelled", "failed"] as const)(
		"is null for a %s job without completed_at",
		(status) => {
			expect(
				jobElapsedMs(job({ status, completed_at: null }), T0 + 5_000),
			).toBeNull();
		},
	);

	it("is 0 when now is before started_at (clock skew)", () => {
		expect(jobElapsedMs(job({ status: "running" }), T0 - 5_000)).toBe(0);
	});

	it("reads timestamps without an offset as UTC", () => {
		expect(
			jobElapsedMs(
				job({ status: "running", started_at: "2026-12-01T10:00:00" }),
				T0 + 45_000,
			),
		).toBe(45_000);
	});
});

describe("jobProgress (criterion 4)", () => {
	it("counts completed and failed items against the total", () => {
		expect(jobProgress(job({ total: 10, completed: 4, failed: 1 }))).toBe(
			50,
		);
	});

	it("returns a fraction for uneven totals", () => {
		expect(
			jobProgress(job({ total: 3, completed: 1, failed: 0 })),
		).toBeCloseTo(100 / 3);
	});

	it("caps at 100", () => {
		expect(jobProgress(job({ total: 10, completed: 10, failed: 5 }))).toBe(
			100,
		);
	});

	it("is 100 for a completed job with no items", () => {
		expect(
			jobProgress(
				job({ status: "completed", total: 0, completed: 0, failed: 0 }),
			),
		).toBe(100);
	});

	it.each(["waiting", "running", "cancelled", "failed"] as const)(
		"is 0 for a %s job with no items",
		(status) => {
			expect(
				jobProgress(job({ status, total: 0, completed: 0, failed: 0 })),
			).toBe(0);
		},
	);
});

describe("formatDuration (criterion 4)", () => {
	it.each([
		[null, "—"],
		[0, "0s"],
		[45_000, "45s"],
		[45_999, "45s"],
		[60_000, "1m 00s"],
		[125_000, "2m 05s"],
		[3_599_000, "59m 59s"],
		[3_600_000, "1h 00m 00s"],
		[3_723_000, "1h 02m 03s"],
		[36_000_000 + 61_000, "10h 01m 01s"],
	] as const)("%j -> %s", (ms, text) => {
		expect(formatDuration(ms)).toBe(text);
	});
});

describe("JOB_STATUS_COLORS (criterion 4)", () => {
	it("has an entry for every job status", () => {
		expect(Object.keys(JOB_STATUS_COLORS).sort()).toEqual(
			[...STATUSES].sort(),
		);
	});

	it("uses a non-empty, distinct colour per status", () => {
		const values = STATUSES.map((status) => JOB_STATUS_COLORS[status]);
		for (const value of values) {
			expect(value.trim()).not.toBe("");
		}
		expect(new Set(values).size).toBe(STATUSES.length);
	});
});

describe("patchJobPage (criterion 6)", () => {
	const noFilters = { name: "", status: null };

	function pageOfJobs(): Job[] {
		return [
			job({ id: 3, name: "Third" }),
			job({ id: 1 }),
			job({ id: 2, name: "Second", status: "waiting", started_at: null }),
		];
	}

	it("replaces the matching row in a new array", () => {
		const jobs = pageOfJobs();
		const snapshot = structuredClone(jobs);

		const result = patchJobPage(
			jobs,
			payload({ completed: 9, status: "running" }),
			noFilters,
		);

		expect(result).not.toBeNull();
		expect(result).not.toBe(jobs);
		expect(result).toHaveLength(3);
		expect(result?.map((j) => j.id)).toEqual([3, 1, 2]);
		expect(result?.[1]).toMatchObject({
			id: 1,
			completed: 9,
			status: "running",
		});
		expect(result?.[0]).toBe(jobs[0]);
		expect(result?.[2]).toBe(jobs[2]);
		expect(jobs).toEqual(snapshot);
	});

	it("patches a status change when no status filter is set", () => {
		const result = patchJobPage(
			pageOfJobs(),
			payload({
				status: "completed",
				completed: 9,
				completed_at: "2026-12-01T10:05:00Z",
			}),
			noFilters,
		);
		expect(result?.[1]).toMatchObject({
			status: "completed",
			completed_at: "2026-12-01T10:05:00Z",
		});
	});

	it("patches when the job still matches the status filter", () => {
		const result = patchJobPage(
			pageOfJobs(),
			payload({ status: "running", completed: 6 }),
			{ name: "", status: "running" },
		);
		expect(result?.[1]).toMatchObject({ completed: 6 });
	});

	it("returns null when the job no longer matches the status filter", () => {
		const jobs = pageOfJobs();
		const snapshot = structuredClone(jobs);
		expect(
			patchJobPage(jobs, payload({ status: "completed" }), {
				name: "",
				status: "running",
			}),
		).toBeNull();
		expect(jobs).toEqual(snapshot);
	});

	it("returns null for a job that is not on the page", () => {
		const jobs = pageOfJobs();
		const snapshot = structuredClone(jobs);
		expect(patchJobPage(jobs, payload({ id: 99 }), noFilters)).toBeNull();
		expect(jobs).toEqual(snapshot);
	});

	it("returns null for a deleted job", () => {
		const jobs = pageOfJobs();
		const snapshot = structuredClone(jobs);
		expect(
			patchJobPage(jobs, payload({ deleting: true }), noFilters),
		).toBeNull();
		expect(jobs).toEqual(snapshot);
	});

	it("returns null for an empty page", () => {
		expect(patchJobPage([], payload(), noFilters)).toBeNull();
	});
});

describe("job schemas (criterion 3)", () => {
	it("accepts exactly the six sort keys", () => {
		for (const key of [
			"id",
			"name",
			"status",
			"started_at",
			"elapsed",
			"progress",
		]) {
			expect(JobSortKeySchema.safeParse(key).success).toBe(true);
		}
		expect(JobSortKeySchema.options).toHaveLength(6);
		expect(JobSortKeySchema.safeParse("created_at").success).toBe(false);
	});

	it("accepts asc and desc only", () => {
		expect(SortDirectionSchema.safeParse("asc").success).toBe(true);
		expect(SortDirectionSchema.safeParse("desc").success).toBe(true);
		expect(SortDirectionSchema.safeParse("up").success).toBe(false);
	});

	it("trims the job name filter", () => {
		expect(
			JobFiltersSchema.parse({ name: "  corpus  ", status: null }),
		).toEqual({ name: "corpus", status: null });
	});

	it("accepts a job status or null", () => {
		for (const status of STATUSES) {
			expect(
				JobFiltersSchema.safeParse({ name: "", status }).success,
			).toBe(true);
		}
		expect(
			JobFiltersSchema.safeParse({ name: "", status: null }).success,
		).toBe(true);
		expect(
			JobFiltersSchema.safeParse({ name: "", status: "bogus" }).success,
		).toBe(false);
	});

	it("limits the job name to 200 characters", () => {
		expect(
			JobFiltersSchema.safeParse({ name: "a".repeat(200), status: null })
				.success,
		).toBe(true);
		expect(
			JobFiltersSchema.safeParse({ name: "a".repeat(201), status: null })
				.success,
		).toBe(false);
	});
});

describe("JobPageParamSchema (criterion 3)", () => {
	it("parses plain digit strings within range to numbers", () => {
		expect(JobPageParamSchema.parse("1")).toBe(1);
		expect(JobPageParamSchema.parse("42")).toBe(42);
		expect(JobPageParamSchema.parse(String(MAX_JOB_PAGE))).toBe(
			MAX_JOB_PAGE,
		);
		expect(MAX_JOB_PAGE).toBe(1_000_000);
	});

	it("rejects pages outside 1..MAX_JOB_PAGE", () => {
		expect(JobPageParamSchema.safeParse("0").success).toBe(false);
		expect(
			JobPageParamSchema.safeParse(String(MAX_JOB_PAGE + 1)).success,
		).toBe(false);
	});

	it("rejects numeric forms that are not plain digits", () => {
		for (const value of ["1e3", "0x10", "x2", "2x", ""]) {
			expect(JobPageParamSchema.safeParse(value).success).toBe(false);
		}
	});

	// Number(" 2") and Number("+2") are 2, so only the start anchor rejects these.
	it("rejects leading characters before the digits", () => {
		expect(JobPageParamSchema.safeParse(" 2").success).toBe(false);
		expect(JobPageParamSchema.safeParse("+2").success).toBe(false);
	});

	// Number("2 ") is 2, so only the end anchor rejects this.
	it("rejects trailing characters after the digits", () => {
		expect(JobPageParamSchema.safeParse("2 ").success).toBe(false);
		expect(JobPageParamSchema.safeParse("2\n").success).toBe(false);
	});
});
