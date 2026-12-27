import type {
	AnalyticsItem,
	KbEntitySummary,
	KbNetworkEdge,
	KbNetworkNode,
	TopicEntityMatrix,
	TypeBreakdownNode,
} from "#lib/clients/core/types.gen.ts";
import type {
	BarChartItem,
	HeatmapAxisItem,
	HeatmapCell,
	NetworkEdge,
	NetworkNode,
	TreemapNode,
} from "#lib/components/charts/index.ts";
import { conceptColor } from "#lib/features/common/concept-colors.ts";
import { topicFilterSchema } from "#lib/features/common/document-filters.ts";
import { sanitizeText } from "#lib/features/common/sanitizers.ts";

/** `href(topic)`, or nothing when documents can't be filtered by the topic. */
function topicHref(
	topic: string,
	href: (topic: string) => string,
): string | undefined {
	return topicFilterSchema.safeParse(topic).success ? href(topic) : undefined;
}

/**
 * One bar per topic, linked to `href(name)` unless documents can't be filtered by the name. The raw
 * name is the id, because sanitized names may no longer be unique.
 */
export function topicItems(
	topics: AnalyticsItem[],
	href: (topic: string) => string,
): BarChartItem[] {
	return topics.map(({ display, value }) => ({
		id: display,
		label: sanitizeText(display),
		value,
		href: topicHref(display, href),
	}));
}

/** One bar per KB entity, grouped by type and linked to `href(id)`. */
export function entityItems(
	entities: KbEntitySummary[],
	href: (id: number) => string,
): BarChartItem[] {
	return entities.map((entity) => ({
		id: String(entity.id),
		label: sanitizeText(entity.canonical_name),
		group: sanitizeText(entity.ontology_name),
		color: conceptColor(entity.color),
		value: entity.mention_count,
		href: href(entity.id),
	}));
}

/** One treemap node per ontology node, linked to `href(path)` when given. */
export function typeNodes(
	nodes: TypeBreakdownNode[],
	href?: (path: string) => string,
): TreemapNode[] {
	return nodes.map((node) => ({
		id: node.path,
		parentId: node.parent_path,
		label: sanitizeText(node.name),
		color: conceptColor(node.color),
		value: node.mention_count,
		href: href?.(node.path),
	}));
}

/** One network node per KB entity, linked to `href(id)`. */
export function networkNodes(
	nodes: KbNetworkNode[],
	href: (id: number) => string,
): NetworkNode[] {
	return nodes.map((node) => ({
		id: String(node.kb_id),
		label: sanitizeText(node.name),
		group: sanitizeText(node.ontology_name),
		color: conceptColor(node.color),
		value: node.mention_count,
		href: href(node.kb_id),
	}));
}

/** One network edge per pair of KB entities, weighted by the sentences they share. */
export function networkEdges(edges: KbNetworkEdge[]): NetworkEdge[] {
	return edges.map((edge) => ({
		source: String(edge.source),
		target: String(edge.target),
		weight: edge.shared_sentence_count,
	}));
}

/**
 * One heatmap row per topic and one column per KB entity. The raw topic name is the id, because
 * sanitized names may no longer be unique.
 */
export function matrixAxes({ topics, entities }: TopicEntityMatrix): {
	rows: HeatmapAxisItem[];
	columns: HeatmapAxisItem[];
} {
	return {
		rows: topics.map((topic) => ({
			id: topic,
			label: sanitizeText(topic),
		})),
		columns: entities.map((entity) => ({
			id: String(entity.kb_id),
			label: sanitizeText(entity.name),
		})),
	};
}

/**
 * One heatmap cell per topic and KB entity that share sentences, linked to `href(topic, id)` unless
 * documents can't be filtered by the topic.
 */
export function matrixCells(
	{ cells }: TopicEntityMatrix,
	href: (topic: string, kbId: number) => string,
): HeatmapCell[] {
	return cells.map((cell) => ({
		row: cell.topic,
		column: String(cell.kb_id),
		value: cell.sentence_count,
		href: topicHref(cell.topic, (topic) => href(topic, cell.kb_id)),
	}));
}

/**
 * `part` of `total` as a whole percentage, or `null` when `total` is 0. Only exact values read as
 * "0%" or "100%".
 */
export function coverage(part: number, total: number): string | null {
	if (total === 0) return null;
	const percent = (part / total) * 100;
	if (percent > 0 && percent < 1) return "<1%";
	if (percent > 99 && percent < 100) return ">99%";
	return `${Math.round(percent)}%`;
}

/** The `ChartPanel` status of a query. Loaded data stays visible when a later refetch fails. */
export function panelStatus<T>(
	{ data, isError }: { data: T | undefined; isError: boolean },
	isEmpty: (data: T) => boolean,
): "loading" | "empty" | "error" | "ready" {
	if (data === undefined) return isError ? "error" : "loading";
	return isEmpty(data) ? "empty" : "ready";
}
