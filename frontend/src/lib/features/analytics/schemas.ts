import type {
	AnnotationCooccurrenceBy,
	AnnotationGroupBy,
} from "#lib/clients/core/types.gen.ts";
import { z } from "zod";

export const GROUP_BY_OPTIONS = [
	"type",
	"mapping",
	"value",
	"node",
] as const satisfies readonly AnnotationGroupBy[];
export type GroupBy = (typeof GROUP_BY_OPTIONS)[number];

export const MAX_GROUP_BY = 3;
const MAX_LIMIT = 1000;
const MAX_DEPTH = 10;
const MAX_NODE_LENGTH = 255;
const NODE_PATH = /^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$/;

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
	node: z
		.string()
		.trim()
		.refine(
			(value) =>
				value === "" ||
				(value.length <= MAX_NODE_LENGTH && NODE_PATH.test(value)),
			`Node must be labels of letters, digits, _ and - separated by ., at most ${MAX_NODE_LENGTH} characters.`,
		)
		.transform((value) => value || undefined),
	depth: z
		.string()
		.refine(
			(value) => value === "" || isWholeNumberInRange(value, MAX_DEPTH),
			`Depth must be a whole number from 1 to ${MAX_DEPTH}.`,
		)
		.transform((value) => (value ? Number(value) : undefined)),
});

export type AnnotationCountsFiltersInput = z.input<
	typeof annotationCountsFiltersSchema
>;
export type AnnotationCountsFilters = z.output<
	typeof annotationCountsFiltersSchema
>;

export const COOCCURRENCE_BY_OPTIONS = [
	"type",
	"mapping",
	"value",
] as const satisfies readonly AnnotationCooccurrenceBy[];
export type CooccurrenceBy = (typeof COOCCURRENCE_BY_OPTIONS)[number];

const MAX_TOP = 200;

export const annotationCooccurrenceFiltersSchema = z.object({
	by: z.enum(COOCCURRENCE_BY_OPTIONS),
	top: z
		.string()
		.refine(
			(value) => isWholeNumberInRange(value, MAX_TOP),
			`Top must be a whole number from 1 to ${MAX_TOP}.`,
		)
		.transform(Number),
	min_count: z
		.string()
		.refine(
			(value) => isWholeNumberInRange(value, Number.MAX_SAFE_INTEGER),
			"Min count must be a whole number of at least 1.",
		)
		.transform(Number),
	type: z
		.string()
		.trim()
		.transform((value) => value || undefined),
});

export type AnnotationCooccurrenceFiltersInput = z.input<
	typeof annotationCooccurrenceFiltersSchema
>;
export type AnnotationCooccurrenceFilters = z.output<
	typeof annotationCooccurrenceFiltersSchema
>;
