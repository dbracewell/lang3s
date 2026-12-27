import type {
	AnalyticsItem,
	KbEntitySummary,
	KbNetwork,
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

/** The item with the highest value, the first one on a tie. Nothing when no value is above 0. */
function highest<T>(
	items: T[] | undefined,
	valueOf: (item: T) => number,
): T | undefined {
	let best: T | undefined;
	let max = 0;
	for (const item of items ?? []) {
		if (valueOf(item) > max) {
			best = item;
			max = valueOf(item);
		}
	}
	return best;
}

/** For example "1 mention" or "1,400 mentions". */
function count(value: number, noun: string): string {
	return `${value.toLocaleString()} ${noun}${value === 1 ? "" : "s"}`;
}

/** A suggestion of where to start, linked as a whole to `href`. */
export type StartingPoint = {
	id: "topic" | "entity" | "pair" | "type";
	text: string;
	href: string;
};

/**
 * The largest topic, most mentioned entity, most connected pair and most common entity type, in
 * that order. One without data, or whose top item can't be linked, is left out.
 */
export function startingPoints(
	data: {
		topics?: AnalyticsItem[];
		entities?: KbEntitySummary[];
		network?: KbNetwork;
		entityTypes?: TypeBreakdownNode[];
	},
	hrefs: {
		topic: (topic: string) => string;
		entity: (id: number) => string;
		entityType: (path: string) => string;
	},
): StartingPoint[] {
	const points: StartingPoint[] = [];

	const topic = highest(data.topics, ({ value }) => value);
	const href = topic && topicHref(topic.display, hrefs.topic);
	if (href) {
		points.push({
			id: "topic",
			text: `The largest topic is ${sanitizeText(topic.display)}, with ${count(topic.value, "sentence")}.`,
			href,
		});
	}

	const entity = highest(data.entities, (item) => item.mention_count);
	if (entity) {
		points.push({
			id: "entity",
			text: `The most mentioned entity is ${sanitizeText(entity.canonical_name)}, with ${count(entity.mention_count, "mention")}.`,
			href: hrefs.entity(entity.id),
		});
	}

	const edge = highest(
		data.network?.edges,
		(item) => item.shared_sentence_count,
	);
	if (data.network && edge) {
		// The sort is stable, so equal mentions keep the order of the nodes.
		const [first, second] = data.network.nodes
			.filter(
				({ kb_id }) => kb_id === edge.source || kb_id === edge.target,
			)
			.sort((a, b) => b.mention_count - a.mention_count);
		if (second) {
			points.push({
				id: "pair",
				text: `Among the top entities, ${sanitizeText(first.name)} and ${sanitizeText(second.name)} share the most sentences: ${edge.shared_sentence_count.toLocaleString()}.`,
				href: hrefs.entity(first.kb_id),
			});
		}
	}

	const type = highest(data.entityTypes, (node) => node.mention_count);
	if (type) {
		points.push({
			id: "type",
			text: `The most common entity type is ${sanitizeText(type.name)}, with ${count(type.mention_count, "direct mention")}.`,
			href: hrefs.entityType(type.path),
		});
	}

	return points;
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
