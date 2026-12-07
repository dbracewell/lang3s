import { describe, expect, it } from "vitest";
import type { GlobalMetadataBySource } from "#lib/clients/core/types.gen.ts";
import {
	AGGREGATION_OPTIONS,
	ANALYTICS_CATEGORIES,
	CATEGORY_DISPLAYS,
	CATEGORY_VALUES,
	DEFAULT_DISPLAYS,
	DEFAULT_VALUES,
	DISPLAY_LABELS,
	fallbackDisplay,
	fallbackValue,
	isMetadataCategory,
	metadataKeyNames,
	NUMERIC_OR_BOOLEAN_DATA_TYPES,
	VALUE_LABELS,
} from "./schemas.ts";

describe("analytics schemas", () => {
	it("exposes the five categories in order with exact labels", () => {
		expect(ANALYTICS_CATEGORIES).toEqual([
			{ value: "annotation", label: "Annotation" },
			{ value: "topic", label: "Topic" },
			{ value: "annotation_metadata", label: "Annotation metadata" },
			{ value: "sentence_metadata", label: "Sentence metadata" },
			{ value: "document_metadata", label: "Document metadata" },
		]);
	});

	it("defines allowed displays and defaults per category", () => {
		expect(DISPLAY_LABELS).toEqual({
			ontology_node: "Ontology node",
			ontology_node_content: "Ontology node + content",
			normalized_content: "Normalized content",
			topic_name: "Topic name",
			metadata_value: "Metadata value",
			metadata_name: "Metadata name",
			metadata_name_value: "Metadata name + value",
		});

		expect(CATEGORY_DISPLAYS.annotation).toEqual([
			{ value: "ontology_node", label: "Ontology node" },
			{
				value: "ontology_node_content",
				label: "Ontology node + content",
			},
			{ value: "normalized_content", label: "Normalized content" },
		]);
		expect(CATEGORY_DISPLAYS.topic).toEqual([
			{ value: "topic_name", label: "Topic name" },
		]);

		const metadataDisplays = [
			{ value: "metadata_value", label: "Metadata value" },
			{ value: "metadata_name", label: "Metadata name" },
			{ value: "metadata_name_value", label: "Metadata name + value" },
		];
		expect(CATEGORY_DISPLAYS.annotation_metadata).toEqual(metadataDisplays);
		expect(CATEGORY_DISPLAYS.sentence_metadata).toEqual(metadataDisplays);
		expect(CATEGORY_DISPLAYS.document_metadata).toEqual(metadataDisplays);

		expect(DEFAULT_DISPLAYS).toEqual({
			annotation: "ontology_node",
			topic: "topic_name",
			annotation_metadata: "metadata_value",
			sentence_metadata: "metadata_value",
			document_metadata: "metadata_value",
		});
	});

	it("defines allowed values, defaults, and aggregation options", () => {
		expect(VALUE_LABELS).toEqual({
			mention_count: "Mention count",
			sentence_count: "Sentence count",
			document_count: "Document count",
			metadata_value: "Metadata value",
		});

		expect(CATEGORY_VALUES.annotation.map((o) => o.value)).toEqual([
			"mention_count",
			"sentence_count",
			"document_count",
		]);
		expect(CATEGORY_VALUES.topic.map((o) => o.value)).toEqual([
			"sentence_count",
			"document_count",
		]);
		expect(CATEGORY_VALUES.annotation_metadata.map((o) => o.value)).toEqual(
			[
				"mention_count",
				"sentence_count",
				"document_count",
				"metadata_value",
			],
		);
		expect(CATEGORY_VALUES.sentence_metadata.map((o) => o.value)).toEqual([
			"sentence_count",
			"document_count",
			"metadata_value",
		]);
		expect(CATEGORY_VALUES.document_metadata.map((o) => o.value)).toEqual([
			"document_count",
			"metadata_value",
		]);

		expect(DEFAULT_VALUES).toEqual({
			annotation: "mention_count",
			topic: "sentence_count",
			annotation_metadata: "mention_count",
			sentence_metadata: "sentence_count",
			document_metadata: "document_count",
		});

		expect(AGGREGATION_OPTIONS).toEqual([
			{ value: "mean", label: "Mean" },
			{ value: "sum", label: "Sum" },
		]);
	});

	it("identifies metadata categories", () => {
		expect(isMetadataCategory("annotation")).toBe(false);
		expect(isMetadataCategory("topic")).toBe(false);
		expect(isMetadataCategory("annotation_metadata")).toBe(true);
		expect(isMetadataCategory("sentence_metadata")).toBe(true);
		expect(isMetadataCategory("document_metadata")).toBe(true);
	});

	it("falls back display and value when incompatible with the next category", () => {
		expect(fallbackDisplay("annotation", "normalized_content")).toBe(
			"normalized_content",
		);
		expect(fallbackDisplay("topic", "normalized_content")).toBe(
			"topic_name",
		);
		expect(fallbackDisplay("document_metadata", "ontology_node")).toBe(
			"metadata_value",
		);

		expect(fallbackValue("topic", "document_count")).toBe("document_count");
		expect(fallbackValue("topic", "mention_count")).toBe("sentence_count");
		expect(fallbackValue("document_metadata", "sentence_count")).toBe(
			"document_count",
		);
		expect(fallbackValue("sentence_metadata", "metadata_value")).toBe(
			"metadata_value",
		);
	});

	it("filters and sorts metadata key names by source and value metric", () => {
		expect(Array.from(NUMERIC_OR_BOOLEAN_DATA_TYPES).sort()).toEqual([
			"boolean",
			"float",
			"int",
		]);

		const bySource: GlobalMetadataBySource = {
			annotations: {
				a1: {
					id: "a1",
					source: "annotation",
					name: "sentiment",
					data_type: "string",
				},
				a2: {
					id: "a2",
					source: "annotation",
					name: "confidence",
					data_type: "float",
				},
			},
			sentences: {
				s1: {
					id: "s1",
					source: "sentence",
					name: "word_count",
					data_type: "int",
				},
				s2: {
					id: "s2",
					source: "sentence",
					name: "speaker",
					data_type: "string",
				},
				s3: {
					id: "s3",
					source: "sentence",
					name: "is_quoted",
					data_type: "boolean",
				},
			},
			documents: {
				d1: {
					id: "d1",
					source: "document",
					name: "published_at",
					data_type: "date",
				},
				d2: {
					id: "d2",
					source: "document",
					name: "tags",
					data_type: "string_array",
				},
				d3: {
					id: "d3",
					source: "document",
					name: "year",
					data_type: "int",
				},
			},
		};

		expect(
			metadataKeyNames(undefined, "annotation_metadata", "mention_count"),
		).toEqual([]);
		expect(
			metadataKeyNames(bySource, "annotation", "mention_count"),
		).toEqual([]);
		expect(metadataKeyNames(bySource, "topic", "sentence_count")).toEqual(
			[],
		);

		// Count metrics include all registered keys for the source, sorted.
		expect(
			metadataKeyNames(bySource, "annotation_metadata", "mention_count"),
		).toEqual(["confidence", "sentiment"]);
		expect(
			metadataKeyNames(bySource, "sentence_metadata", "sentence_count"),
		).toEqual(["is_quoted", "speaker", "word_count"]);
		expect(
			metadataKeyNames(bySource, "document_metadata", "document_count"),
		).toEqual(["published_at", "tags", "year"]);

		// metadata_value keeps only int, float, and boolean keys.
		expect(
			metadataKeyNames(bySource, "annotation_metadata", "metadata_value"),
		).toEqual(["confidence"]);
		expect(
			metadataKeyNames(bySource, "sentence_metadata", "metadata_value"),
		).toEqual(["is_quoted", "word_count"]);
		expect(
			metadataKeyNames(bySource, "document_metadata", "metadata_value"),
		).toEqual(["year"]);
	});
});
