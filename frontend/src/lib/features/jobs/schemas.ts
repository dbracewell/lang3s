import { zJobStatus } from "#lib/clients/core/zod.gen.ts";
import { z } from "zod";

export const JOB_SORT_KEYS = [
	"id",
	"name",
	"status",
	"started_at",
	"elapsed",
	"progress",
] as const;

export const JobSortKeySchema = z.enum(JOB_SORT_KEYS);
export type JobSortKey = z.infer<typeof JobSortKeySchema>;

export const SortDirectionSchema = z.enum(["asc", "desc"]);
export type SortDirection = z.infer<typeof SortDirectionSchema>;

export const JobFiltersSchema = z.object({
	name: z.string().trim().max(200),
	status: zJobStatus.nullable(),
});
export type JobFilters = z.infer<typeof JobFiltersSchema>;

/** Largest page the `GET /job` endpoint accepts as a cursor. */
export const MAX_JOB_PAGE = 1_000_000;

/** A `?page=` URL value: plain digits naming a page the API accepts. */
export const JobPageParamSchema = z
	.string()
	.regex(/^\d+$/)
	.transform(Number)
	.pipe(z.int().min(1).max(MAX_JOB_PAGE));
