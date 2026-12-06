import type {
	AnalyticsCategory,
	AnalyticsUnit,
	AnnotationCooccurrenceBy,
	GlobalMetadataBySource,
} from "#lib/clients/core/types.gen.ts";
import { z } from "zod";

const MAX_NODE_LENGTH = 255;
const NODE_PATH = /^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$/;

/** The API's cap on node paths per counts request. */
export const MAX_NODES = 50;

const isWholeNumberInRange = (value: string, max: number) =>
	/^\d+$/.test(value) && Number(value) >= 1 && Number(value) <= max;

/** The categories the counts page offers, in display order. Topics are not offered yet. */
export const COUNTS_CATEGORIES = [
	{ value: "node", label: "Ontology nodes" },
	{ value: "annotation_metadata", label: "Annotation metadata" },
	{ value: "sentence_metadata", label: "Sentence metadata" },
	{ value: "document_metadata", label: "Document metadata" },
] as const satisfies readonly { value: AnalyticsCategory; label: string }[];
export type CountsCategory = (typeof COUNTS_CATEGORIES)[number]["value"];

/** The counting units, from finest to coarsest. */
export const UNIT_OPTIONS = [
	{ value: "mention", label: "Mentions" },
	{ value: "sentence", label: "Sentences" },
	{ value: "document", label: "Documents" },
] as const satisfies readonly { value: AnalyticsUnit; label: string }[];
export type CountsUnit = (typeof UNIT_OPTIONS)[number]["value"];

/** The units each category allows (story 074), from finest to coarsest. */
export const CATEGORY_UNITS: Record<CountsCategory, readonly CountsUnit[]> = {
	node: ["mention", "sentence", "document"],
	annotation_metadata: ["mention", "sentence", "document"],
	sentence_metadata: ["sentence", "document"],
	document_metadata: ["document"],
};

/** Keeps `unit` when `category` allows it, otherwise returns the finest unit the category allows. */
export function fallbackUnit(
	category: CountsCategory,
	unit: CountsUnit,
): CountsUnit {
	const allowed = CATEGORY_UNITS[category];
	return allowed.includes(unit) ? unit : allowed[0]!;
}

type MetadataSource = keyof GlobalMetadataBySource;

const METADATA_SOURCES: Partial<Record<CountsCategory, MetadataSource>> = {
	annotation_metadata: "annotations",
	sentence_metadata: "sentences",
	document_metadata: "documents",
};

/** The `metadataGetBySource` source of a metadata category, or `undefined` for ontology nodes. */
export function metadataSourceFor(
	category: CountsCategory,
): MetadataSource | undefined {
	return METADATA_SOURCES[category];
}

/** The sorted, de-duplicated metadata names registered for the source of `category`. */
export function metadataKeyNames(
	bySource: GlobalMetadataBySource | undefined,
	category: CountsCategory,
): string[] {
	const source = metadataSourceFor(category);
	if (!bySource || !source) {
		return [];
	}
	const names = Object.values(bySource[source]).map((entry) => entry.name);
	return [...new Set(names)].sort();
}

/** One ontology node path, validated with the API's rule. */
export const nodePathSchema = z
	.string()
	.trim()
	.refine(
		(value) => value.length <= MAX_NODE_LENGTH && NODE_PATH.test(value),
		`Node must be labels of letters, digits, _ and - separated by ., at most ${MAX_NODE_LENGTH} characters.`,
	);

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
