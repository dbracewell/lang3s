import type {
	AnalyticsDisplay,
	AnalyticsValue,
	DataType,
	GlobalMetadataBySource,
	MetadataAggregation,
	QueryCategory,
} from "#lib/clients/core/types.gen.ts";

export type CategoryOption = {
	value: QueryCategory;
	label: string;
};

export type DisplayOption = {
	value: AnalyticsDisplay;
	label: string;
};

export type ValueOption = {
	value: AnalyticsValue;
	label: string;
};

export type AggregationOption = {
	value: MetadataAggregation;
	label: string;
};

export const ANALYTICS_CATEGORIES: ReadonlyArray<CategoryOption> = [
	{ value: "annotation", label: "Annotation" },
	{ value: "topic", label: "Topic" },
	{ value: "annotation_metadata", label: "Annotation metadata" },
	{ value: "sentence_metadata", label: "Sentence metadata" },
	{ value: "document_metadata", label: "Document metadata" },
];

export const DISPLAY_LABELS: Record<AnalyticsDisplay, string> = {
	ontology_node: "Ontology node",
	ontology_node_content: "Ontology node + content",
	normalized_content: "Normalized content",
	topic_name: "Topic name",
	metadata_value: "Metadata value",
	metadata_name: "Metadata name",
	metadata_name_value: "Metadata name + value",
};

const METADATA_DISPLAYS: ReadonlyArray<AnalyticsDisplay> = [
	"metadata_value",
	"metadata_name",
	"metadata_name_value",
];

function displayOptions(
	values: ReadonlyArray<AnalyticsDisplay>,
): ReadonlyArray<DisplayOption> {
	return values.map((value) => ({ value, label: DISPLAY_LABELS[value] }));
}

export const CATEGORY_DISPLAYS: Record<
	QueryCategory,
	ReadonlyArray<DisplayOption>
> = {
	annotation: displayOptions([
		"ontology_node",
		"ontology_node_content",
		"normalized_content",
	]),
	topic: displayOptions(["topic_name"]),
	annotation_metadata: displayOptions(METADATA_DISPLAYS),
	sentence_metadata: displayOptions(METADATA_DISPLAYS),
	document_metadata: displayOptions(METADATA_DISPLAYS),
};

export const DEFAULT_DISPLAYS: Record<QueryCategory, AnalyticsDisplay> = {
	annotation: "ontology_node",
	topic: "topic_name",
	annotation_metadata: "metadata_value",
	sentence_metadata: "metadata_value",
	document_metadata: "metadata_value",
};

export const VALUE_LABELS: Record<AnalyticsValue, string> = {
	mention_count: "Mention count",
	sentence_count: "Sentence count",
	document_count: "Document count",
	metadata_value: "Metadata value",
};

function valueOptions(
	values: ReadonlyArray<AnalyticsValue>,
): ReadonlyArray<ValueOption> {
	return values.map((value) => ({ value, label: VALUE_LABELS[value] }));
}

export const CATEGORY_VALUES: Record<
	QueryCategory,
	ReadonlyArray<ValueOption>
> = {
	annotation: valueOptions([
		"mention_count",
		"sentence_count",
		"document_count",
	]),
	topic: valueOptions(["sentence_count", "document_count"]),
	annotation_metadata: valueOptions([
		"mention_count",
		"sentence_count",
		"document_count",
		"metadata_value",
	]),
	sentence_metadata: valueOptions([
		"sentence_count",
		"document_count",
		"metadata_value",
	]),
	document_metadata: valueOptions(["document_count", "metadata_value"]),
};

export const DEFAULT_VALUES: Record<QueryCategory, AnalyticsValue> = {
	annotation: "mention_count",
	topic: "sentence_count",
	annotation_metadata: "mention_count",
	sentence_metadata: "sentence_count",
	document_metadata: "document_count",
};

export const AGGREGATION_OPTIONS: ReadonlyArray<AggregationOption> = [
	{ value: "mean", label: "Mean" },
	{ value: "sum", label: "Sum" },
];

export const NUMERIC_OR_BOOLEAN_DATA_TYPES: ReadonlySet<DataType> = new Set([
	"int",
	"float",
	"boolean",
]);

const METADATA_CATEGORY_SOURCE: Partial<
	Record<QueryCategory, keyof GlobalMetadataBySource>
> = {
	annotation_metadata: "annotations",
	sentence_metadata: "sentences",
	document_metadata: "documents",
};

export function isMetadataCategory(category: QueryCategory): boolean {
	return category in METADATA_CATEGORY_SOURCE;
}

export function fallbackDisplay(
	category: QueryCategory,
	current: AnalyticsDisplay,
): AnalyticsDisplay {
	const allowed = CATEGORY_DISPLAYS[category];
	return allowed.some((option) => option.value === current)
		? current
		: DEFAULT_DISPLAYS[category];
}

export function fallbackValue(
	category: QueryCategory,
	current: AnalyticsValue,
): AnalyticsValue {
	const allowed = CATEGORY_VALUES[category];
	return allowed.some((option) => option.value === current)
		? current
		: DEFAULT_VALUES[category];
}

export function metadataKeyNames(
	bySource: GlobalMetadataBySource | undefined,
	category: QueryCategory,
	value: AnalyticsValue,
): string[] {
	if (!bySource) return [];
	const source = METADATA_CATEGORY_SOURCE[category];
	if (!source) return [];
	return Object.values(bySource[source])
		.filter(
			(entry) =>
				value !== "metadata_value" ||
				NUMERIC_OR_BOOLEAN_DATA_TYPES.has(entry.data_type),
		)
		.map((entry) => entry.name)
		.sort((a, b) => a.localeCompare(b));
}

/** Largest page the `GET /analytics/entity_counts` endpoint accepts as a cursor. */
export const MAX_ENTITY_PAGE = 1_000_000;
