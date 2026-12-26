import type {
	AnalyticsItem,
	KbEntitySummary,
	KbNetworkEdge,
	KbNetworkNode,
	TypeBreakdownNode,
} from "#lib/clients/core/types.gen.ts";
import type {
	BarChartItem,
	NetworkEdge,
	NetworkNode,
	TreemapNode,
} from "#lib/components/charts/index.ts";
import { conceptColor } from "#lib/features/common/concept-colors.ts";
import { topicFilterSchema } from "#lib/features/common/document-filters.ts";
import { sanitizeText } from "#lib/features/common/sanitizers.ts";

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
		href: topicFilterSchema.safeParse(display).success
			? href(display)
			: undefined,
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
