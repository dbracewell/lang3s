import type { AnnotationGroupBy } from "#lib/clients/core/types.gen.ts";
import { z } from "zod";

export const GROUP_BY_OPTIONS = [
	"type",
	"mapping",
	"value",
] as const satisfies readonly AnnotationGroupBy[];
export type GroupBy = (typeof GROUP_BY_OPTIONS)[number];

export const MAX_GROUP_BY = 3;
const MAX_LIMIT = 1000;

/** Returns the selected options in the fixed order of `GROUP_BY_OPTIONS`, without duplicates. */
export function orderGroupBy(selected: readonly GroupBy[]): GroupBy[] {
	return GROUP_BY_OPTIONS.filter((option) => selected.includes(option));
}

const isWholeNumberInRange = (value: string, max: number) =>
	/^\d+$/.test(value) && Number(value) >= 1 && Number(value) <= max;

export const annotationCountsFiltersSchema = z.object({
	type: z
		.string()
		.trim()
		.transform((value) => value || undefined),
	limit: z
		.string()
		.refine(
			(value) => isWholeNumberInRange(value, MAX_LIMIT),
			`Limit must be a whole number from 1 to ${MAX_LIMIT}.`,
		)
		.transform(Number),
});

export type AnnotationCountsFiltersInput = z.input<
	typeof annotationCountsFiltersSchema
>;
export type AnnotationCountsFilters = z.output<
	typeof annotationCountsFiltersSchema
>;
