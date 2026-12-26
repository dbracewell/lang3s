import {
	hierarchy,
	treemap,
	type HierarchyRectangularNode,
} from "d3-hierarchy";

/** An empty `color` or `href` counts as not given. */
export type TreemapNode = {
	/** Unique within the chart. */
	id: string;
	/** The `id` of another node, or `null` for a root. There may be several roots. */
	parentId: string | null;
	label: string;
	/** What belongs to the node itself, without its descendants. Must be finite and not negative. */
	value: number;
	/** Any CSS colour. Defaults to a theme colour. */
	color?: string;
	href?: string;
};

export type TreemapCell = {
	/** The `id` of the cell's node. */
	id: string;
	label: string;
	/** The labels of the node's ancestors, outermost first. */
	parents: string[];
	value: number;
	color?: string;
	href?: string;
	x: number;
	y: number;
	width: number;
	height: number;
};

type Branch = { node?: TreemapNode; children: Branch[] };

/**
 * One cell per node with a value, which together fill `width` by `height` in proportion to the values.
 * Cells of the same parent are next to each other, also in the result, largest first.
 */
export function treemapCells(
	nodes: TreemapNode[],
	width: number,
	height: number,
): TreemapCell[] {
	const root: Branch = {
		children: branches(Map.groupBy(nodes, ({ parentId }) => parentId)),
	};
	const layout = treemap<Branch>().size([width, height])(
		hierarchy(root)
			// d3 adds up the leaves. Only they have a value here, see `branches`.
			.sum(({ node, children }) =>
				node && children.length === 0 ? node.value : 0,
			)
			.sort((a, b) => b.value! - a.value!),
	);
	return layout.leaves().flatMap((leaf) => toCell(leaf) ?? []);
}

/**
 * The nodes below `parentId` that have a value or a descendant with one. d3 gives a parent only the
 * area of its children, so a parent's own value becomes an extra child with the same node.
 */
function branches(
	byParent: Map<string | null, TreemapNode[]>,
	parentId: string | null = null,
): Branch[] {
	return (byParent.get(parentId) ?? []).flatMap((node) => {
		const children = branches(byParent, node.id);
		const own = node.value > 0 ? [{ node, children: [] }] : [];
		if (children.length === 0) return own;
		return [{ node, children: [...own, ...children] }];
	});
}

function toCell(
	leaf: HierarchyRectangularNode<Branch>,
): TreemapCell | undefined {
	const { node } = leaf.data;
	// Without any value, the root is the only leaf.
	if (!node) return undefined;
	const ancestors = leaf
		.ancestors()
		.flatMap(({ data }) => data.node ?? [])
		.reverse();
	const parents = ancestors.filter(({ id }) => id !== node.id);
	const isOwnValue = parents.length < ancestors.length - 1;
	return {
		id: node.id,
		label: isOwnValue ? `${node.label} (general)` : node.label,
		parents: parents.map(({ label }) => label),
		value: node.value,
		color: node.color,
		href: node.href,
		x: leaf.x0,
		y: leaf.y0,
		width: leaf.x1 - leaf.x0,
		height: leaf.y1 - leaf.y0,
	};
}
