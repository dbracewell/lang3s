import type { Job, JobStatus } from "#lib/clients/core/types.gen.ts";
import type { EventPayloadMap } from "#lib/features/common/events/index.ts";
import type { JobFilters } from "./schemas.ts";

/** Query filter that matches every cached `GET /job` page, whatever its query. */
export const ALL_JOB_PAGES = { queryKey: [{ _id: "jobsListJobs" }] };

/** Tailwind classes for each job status badge. */
export const JOB_STATUS_COLORS: Record<JobStatus, string> = {
	waiting:
		"border-slate-500 bg-slate-500/30 text-slate-700 dark:text-slate-200",
	running: "border-blue-500 bg-blue-500/30 text-blue-700 dark:text-blue-200",
	completed:
		"border-green-500 bg-green-500/30 text-green-700 dark:text-green-200",
	cancelled:
		"border-amber-500 bg-amber-500/30 text-amber-700 dark:text-amber-200",
	failed: "border-red-500 bg-red-500/30 text-red-700 dark:text-red-200",
};

/**
 * Parses a backend timestamp to epoch milliseconds. The backend sends UTC with an
 * explicit offset; a value without one is still read as UTC, never as local time.
 */
export function parseTimestamp(
	value: string | null | undefined,
): number | null {
	if (!value) return null;
	const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(value);
	const ms = Date.parse(hasZone ? value : `${value}Z`);
	return Number.isNaN(ms) ? null : ms;
}

const timestampFormat = new Intl.DateTimeFormat(undefined, {
	dateStyle: "medium",
	timeStyle: "medium",
});

/** Formats a backend (UTC) timestamp in the user's locale and time zone. */
export function formatTimestamp(
	value: string | null | undefined,
	format: Intl.DateTimeFormat = timestampFormat,
): string {
	const ms = parseTimestamp(value);
	return ms == null ? "—" : format.format(ms);
}

export function isJobActive(job: Pick<Job, "status">): boolean {
	return job.status === "waiting" || job.status === "running";
}

/** Milliseconds the job has run, or `null` when it never started. */
export function jobElapsedMs(job: Job, now: number): number | null {
	const start = parseTimestamp(job.started_at);
	if (start == null) return null;
	const end =
		parseTimestamp(job.completed_at) ?? (isJobActive(job) ? now : null);
	if (end == null) return null;
	return Math.max(0, end - start);
}

/** Percentage (0-100) of processed items. */
export function jobProgress(job: Job): number {
	if (job.total <= 0) return job.status === "completed" ? 100 : 0;
	return Math.min(100, ((job.completed + job.failed) / job.total) * 100);
}

export function formatDuration(ms: number | null): string {
	if (ms == null) return "—";
	const totalSeconds = Math.floor(ms / 1000);
	const hours = Math.floor(totalSeconds / 3600);
	const minutes = Math.floor((totalSeconds % 3600) / 60);
	const seconds = totalSeconds % 60;
	const pad = (n: number) => String(n).padStart(2, "0");
	if (hours > 0) return `${hours}h ${pad(minutes)}m ${pad(seconds)}s`;
	if (minutes > 0) return `${minutes}m ${pad(seconds)}s`;
	return `${seconds}s`;
}

export type JobUpdatePayload = EventPayloadMap["job:update"];

/**
 * Applies a `job:update` event to the jobs shown on the current page.
 *
 * Returns the patched list when the job is on the page and still matches `filters`.
 * Returns `null` when the page cannot be patched locally (a new or deleted job, or one
 * that no longer matches the filters), so the caller should refetch the page.
 */
export function patchJobPage(
	jobs: Job[],
	payload: JobUpdatePayload,
	filters: JobFilters,
): Job[] | null {
	if (payload.deleting) return null;
	const index = jobs.findIndex((job) => job.id === payload.id);
	if (index === -1) return null;
	if (filters.status != null && payload.status !== filters.status)
		return null;
	const next = [...jobs];
	next[index] = payload;
	return next;
}
