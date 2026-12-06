import type {
	AnalyticsCategory,
	AnalyticsShow,
	AnalyticsUnit,
	GlobalMetadataBySource,
} from "#lib/clients/core/types.gen.ts";
import { z } from "zod";

const MAX_NODE_LENGTH = 255;
const NODE_PATH = /^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$/;

/** The API's cap on node paths per counts request. */
export const MAX_NODES = 50;

/** The categories the counts and co-occurrence pages offer, in display order. */
export const COUNTS_CATEGORIES = [
	{ value: "node", label: "Ontology nodes" },
	{ value: "annotation_metadata", label: "Annotation metadata" },
	{ value: "sentence_metadata", label: "Sentence metadata" },
	{ value: "document_metadata", label: "Document metadata" },
	{ value: "topic", label: "Topics" },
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
	topic: ["sentence", "document"],
};

/** Keeps `unit` when `category` allows it, otherwise returns the finest unit the category allows. */
export function fallbackUnit(
	category: CountsCategory,
	unit: CountsUnit,
): CountsUnit {
	const allowed = CATEGORY_UNITS[category];
	return allowed.includes(unit) ? unit : allowed[0]!;
}

/** The units both categories allow, finest first. */
export function sharedUnits(
	a: CountsCategory,
	b: CountsCategory,
): CountsUnit[] {
	return CATEGORY_UNITS[a].filter((unit) => CATEGORY_UNITS[b].includes(unit));
}

/** Keeps `unit` when both categories allow it, otherwise returns the finest unit both allow. */
export function fallbackSharedUnit(
	a: CountsCategory,
	b: CountsCategory,
	unit: CountsUnit,
): CountsUnit {
	const shared = sharedUnits(a, b);
	return shared.includes(unit) ? unit : shared[0]!;
}

/** Which parts of an Ontology node item are shown. */
const NODE_SHOWS = [
	{ value: "node", label: "Node" },
	{ value: "node_content", label: "Node:Content" },
	{ value: "content", label: "Content" },
] as const satisfies readonly { value: AnalyticsShow; label: string }[];

/** How a metadata item is labelled. */
const METADATA_SHOWS = [
	{ value: "key", label: "Key" },
	{ value: "value", label: "Value" },
	{ value: "key_value", label: "Key:Value" },
] as const satisfies readonly { value: AnalyticsShow; label: string }[];

/** The Show options of each category; topics have none, since they only show their name. */
export const CATEGORY_SHOWS: Record<
	CountsCategory,
	readonly { value: AnalyticsShow; label: string }[]
> = {
	node: NODE_SHOWS,
	annotation_metadata: METADATA_SHOWS,
	sentence_metadata: METADATA_SHOWS,
	document_metadata: METADATA_SHOWS,
	topic: [],
};

/** The show the API uses for each category when none is sent. */
export const DEFAULT_SHOWS: Record<CountsCategory, AnalyticsShow> = {
	node: "node",
	annotation_metadata: "value",
	sentence_metadata: "value",
	document_metadata: "value",
	topic: "name",
};

type MetadataSource = keyof GlobalMetadataBySource;

const METADATA_SOURCES: Partial<Record<CountsCategory, MetadataSource>> = {
	annotation_metadata: "annotations",
	sentence_metadata: "sentences",
	document_metadata: "documents",
};

/** The `metadataGetBySource` source of a metadata category, or `undefined` for ontology nodes and topics. */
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

/** A minimum co-occurrence count: a whole number of at least 1. */
export const minCountSchema = z
	.string()
	.refine(
		(value) =>
			/^\d+$/.test(value) &&
			Number.isSafeInteger(Number(value)) &&
			Number(value) >= 1,
		"Minimum count must be a whole number of at least 1.",
	)
	.transform(Number);
