import {
	forceCollide,
	forceLink,
	forceManyBody,
	forceSimulation,
	forceX,
	forceY,
	type SimulationNodeDatum,
} from "d3-force";

export type NetworkNode = {
	/** Unique within the chart. */
	id: string;
	label: string;
	/** Sets the size of the node. Must be finite and not negative. */
	value: number;
	/** What kind of thing the node is, shown in its tooltip. */
	group?: string;
	/** Any CSS colour. Defaults to a theme colour. */
	color?: string;
	href?: string;
};

/** Joins two nodes by `id`, without a direction. There is at most one edge for each pair. */
export type NetworkEdge = {
	source: string;
	target: string;
	/** Sets the width of the edge. Must be finite and not negative. */
	weight: number;
};

/** A node with its centre and radius in pixels. */
export type PlacedNode = NetworkNode & { x: number; y: number; radius: number };

/** An edge with the centres of its nodes and its width in pixels. */
export type PlacedEdge = NetworkEdge & {
	x1: number;
	y1: number;
	x2: number;
	y2: number;
	width: number;
};

type Box = { x: number; y: number; width: number; height: number };
type Body = SimulationNodeDatum & { id: string; radius: number };

/** Room for the focus ring of a node at the border of the chart. */
const MARGIN = 5;
/** The least space between two nodes. */
const GAP = 8;

/**
 * Places the nodes within `width` by `height`, with connected nodes near each other and without
 * nodes on top of each other. Both lists keep their order, but edges that name an unknown node are
 * left out. The simulation starts from fixed positions, so the same input gives the same layout.
 */
export function networkLayout(
	nodes: NetworkNode[],
	edges: NetworkEdge[],
	width: number,
	height: number,
): { nodes: PlacedNode[]; edges: PlacedEdge[] } {
	// About the distance between nodes that are spread evenly, but a few nodes stay close together.
	// Small charts get smaller nodes.
	const spacing = Math.min(120, Math.sqrt((width * height) / nodes.length));
	const largestRadius = 6 + Math.min(16, 0.2 * spacing);
	const radiusOf = scale(nodes.map(({ value }) => value));
	const widthOf = scale(edges.map(({ weight }) => weight));
	// The simulation adds its own fields and is centred on 0, 0.
	const bodies = nodes.map(({ id, value }): Body => ({
		id,
		radius: radiusOf(value, 6, largestRadius),
	}));
	const byId = new Map(bodies.map((body) => [body.id, body]));
	const known = edges.filter(
		({ source, target }) => byId.has(source) && byId.has(target),
	);

	const sides = width + height || 1;
	forceSimulation(bodies)
		.force("charge", forceManyBody().strength(-0.07 * spacing ** 2))
		.force(
			"link",
			forceLink<Body, { source: string; target: string }>(
				known.map(({ source, target }) => ({ source, target })),
			)
				.id(({ id }) => id)
				.distance(0.7 * spacing),
		)
		// A stronger pull along the shorter side spreads the nodes over the whole chart.
		.force("x", forceX().strength((0.2 * height) / sides))
		.force("y", forceY().strength((0.2 * width) / sides))
		.force(
			"collide",
			forceCollide<Body>(({ radius }) => radius + GAP / 2).iterations(4),
		)
		// Comes last, so that no other force moves a node out of the chart.
		.force("bounds", () => {
			for (const body of bodies) {
				body.vx = within(body.x! + body.vx!, body, width) - body.x!;
				body.vy = within(body.y! + body.vy!, body, height) - body.y!;
			}
		})
		.stop()
		.tick(300);

	const position = (body: Body) => ({
		x: width / 2 + body.x!,
		y: height / 2 + body.y!,
	});
	return {
		nodes: nodes.map((node, index) => ({
			...node,
			...position(bodies[index]),
			radius: bodies[index].radius,
		})),
		edges: known.map((edge) => {
			const source = position(byId.get(edge.source)!);
			const target = position(byId.get(edge.target)!);
			return {
				...edge,
				x1: source.x,
				y1: source.y,
				x2: target.x,
				y2: target.y,
				width: widthOf(edge.weight, 1, 7),
			};
		}),
	};
}

/** Scales a value from 0 to the largest of `values` to a size from `min` to `max`, by its square root. */
function scale(values: number[]) {
	const largest = Math.max(...values) || 1;
	return (value: number, min: number, max: number) =>
		min + (max - min) * Math.sqrt(value / largest);
}

/** `position`, measured from the centre of a side of `length`, moved so that the body fits in it. */
function within(position: number, { radius }: Body, length: number): number {
	const limit = Math.max(0, length / 2 - radius - MARGIN);
	return Math.max(-limit, Math.min(limit, position));
}

/**
 * The top left corner of each label that fits beside its node, by node id. The largest nodes choose
 * first. A label fits when it is inside `width` by `height` and covers no node and no other label.
 * `labelWidths` and `labelHeights` are by node id. Labels that are not in them yet are left out.
 */
export function placeLabels(
	nodes: PlacedNode[],
	labelWidths: Record<string, number>,
	labelHeights: Record<string, number>,
	width: number,
	height: number,
): Record<string, { x: number; y: number }> {
	const positions: Record<string, { x: number; y: number }> = {};
	const taken = nodes.map(({ x, y, radius }): Box => ({
		x: x - radius,
		y: y - radius,
		width: 2 * radius,
		height: 2 * radius,
	}));
	for (const { id, x, y, radius } of nodes.toSorted(
		(a, b) => b.radius - a.radius,
	)) {
		const size = { width: labelWidths[id], height: labelHeights[id] };
		const left = x - size.width / 2;
		const top = y - size.height / 2;
		// Keeps the label just clear of its own node.
		const distance = radius + 1;
		const box = [
			{ x: left, y: y + distance },
			{ x: left, y: y - distance - size.height },
			{ x: x + distance, y: top },
			{ x: x - distance - size.width, y: top },
		]
			.map((corner) => ({ ...corner, ...size }))
			.find(
				(box) =>
					box.x >= 0 &&
					box.y >= 0 &&
					box.x + box.width <= width &&
					box.y + box.height <= height &&
					!taken.some((other) => overlap(box, other)),
			);
		if (box) {
			taken.push(box);
			positions[id] = box;
		}
	}
	return positions;
}

function overlap(a: Box, b: Box): boolean {
	return (
		a.x < b.x + b.width &&
		b.x < a.x + a.width &&
		a.y < b.y + b.height &&
		b.y < a.y + a.height
	);
}
