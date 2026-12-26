import { describe, expect, it } from "vitest";
import {
	networkLayout,
	placeLabels,
	type NetworkEdge,
	type NetworkNode,
	type PlacedNode,
} from "#lib/components/charts/network-graph.ts";

const WIDTH = 640;
const HEIGHT = 400;

function node(
	id: string,
	value: number,
	extra: Partial<NetworkNode> = {},
): NetworkNode {
	return { id, label: `Label ${id}`, value, ...extra };
}

function edge(source: string, target: string, weight = 2): NetworkEdge {
	return { source, target, weight };
}

const ids = (count: number) =>
	Array.from({ length: count }, (_, index) => String(index + 1));

/** As much as the API returns: three hubs, chains between the others, and ten nodes without edges. */
const LARGEST_NODES = ids(50).map((id) => node(id, Math.ceil(5000 / +id)));
const LARGEST_EDGES = Array.from({ length: 37 }, (_, index) => index + 4)
	.flatMap((id) => [
		[1 + (id % 3), id],
		[id, id + 1],
		[id, id + 10],
	])
	.filter(([, target]) => target <= 40)
	.map(([source, target]) =>
		edge(`${source}`, `${target}`, 2 + (target % 9)),
	);

const NETWORKS: [string, NetworkNode[], NetworkEdge[]][] = [
	["no nodes", [], []],
	["one node", [node("a", 5)], []],
	[
		"two connected nodes",
		[node("a", 5), node("b", 1)],
		[edge("a", "b", 100)],
	],
	["only nodes without edges", ids(12).map((id) => node(id, +id)), []],
	[
		"equal values and weights",
		ids(8).map((id) => node(id, 3)),
		ids(7).map((id) => edge(id, "8")),
	],
	["50 nodes and 100 edges", LARGEST_NODES, LARGEST_EDGES],
];

const byId = (a: { id: string }, b: { id: string }) => (a.id < b.id ? -1 : 1);

describe("networkLayout content", () => {
	it("keeps every field of each node and edge, and leaves the input alone", () => {
		const nodes = [
			node("b", 9, { group: "Person", color: "red", href: "/b" }),
			node("a", 4),
			node("alone", 1),
		];
		const edges = [edge("a", "b", 7)];
		const input = structuredClone({ nodes, edges });

		const layout = networkLayout(nodes, edges, WIDTH, HEIGHT);

		expect({ nodes, edges }).toEqual(input);
		const number = expect.any(Number);
		expect(layout.nodes.toSorted(byId)).toEqual(
			input.nodes
				.map((item) => ({
					...item,
					x: number,
					y: number,
					radius: number,
				}))
				.sort(byId),
		);
		expect(layout.edges).toEqual([
			{
				...input.edges[0],
				x1: number,
				y1: number,
				x2: number,
				y2: number,
				width: number,
			},
		]);
	});

	it("leaves out edges that name an unknown node, and keeps the others in order", () => {
		const known = [edge("b", "c", 3), edge("a", "b", 9), edge("a", "c", 5)];

		const layout = networkLayout(
			["a", "b", "c"].map((id) => node(id, 5)),
			[
				edge("unknown", "a"),
				known[0],
				edge("a", "unknown"),
				known[1],
				edge("unknown", "missing"),
				known[2],
			],
			WIDTH,
			HEIGHT,
		);

		expect(
			layout.edges.map(({ source, target, weight }) =>
				edge(source, target, weight),
			),
		).toEqual(known);
	});
});

describe("networkLayout sizes", () => {
	/** Values that are not in order, with a repeated one. */
	const VALUES = [40, 1, 100_000, 40, 7];

	/** Whether `sizes` compare to each other as `VALUES` do. */
	function expectSizesLikeValues(sizes: number[]) {
		expect(Math.min(...sizes)).toBeGreaterThan(0);
		for (const [i, a] of VALUES.entries()) {
			for (const [j, b] of VALUES.entries()) {
				const message = `sizes ${sizes[i]} and ${sizes[j]} of ${a} and ${b}`;
				if (a === b) expect(sizes[i], message).toBeCloseTo(sizes[j]);
				if (a > b) expect(sizes[i], message).toBeGreaterThan(sizes[j]);
			}
		}
	}

	it("gives larger values larger radii, and equal values equal ones", () => {
		const nodes = VALUES.map((value, index) => node(`${index}`, value));

		const layout = networkLayout(nodes, [], WIDTH, HEIGHT);

		expectSizesLikeValues(
			nodes.map(
				({ id }) => layout.nodes.find((item) => item.id === id)!.radius,
			),
		);
	});

	it("gives heavier edges more width, and equal ones the same", () => {
		const nodes = ["hub", ...VALUES.keys()].map((id) => node(`${id}`, 5));
		const edges = VALUES.map((weight, index) =>
			edge("hub", `${index}`, weight),
		);

		const layout = networkLayout(nodes, edges, WIDTH, HEIGHT);

		expectSizesLikeValues(
			edges.map(
				({ target }) =>
					layout.edges.find((item) => item.target === target)!.width,
			),
		);
	});
});

describe("networkLayout positions", () => {
	describe.each(NETWORKS)("with %s", (_name, nodes, edges) => {
		it("gives the same layout for the same data", () => {
			const layout = networkLayout(nodes, edges, WIDTH, HEIGHT);

			expect(
				networkLayout(
					structuredClone(nodes),
					structuredClone(edges),
					WIDTH,
					HEIGHT,
				),
			).toEqual(layout);
		});

		it.each([280, 900])(
			"keeps nodes inside a width of %d and apart, and joins them by their edges",
			(width) => {
				const layout = networkLayout(nodes, edges, width, HEIGHT);
				const slack = 1e-6;

				expect(layout.nodes).toHaveLength(nodes.length);
				for (const [index, a] of layout.nodes.entries()) {
					expect(a.x - a.radius).toBeGreaterThanOrEqual(-slack);
					expect(a.y - a.radius).toBeGreaterThanOrEqual(-slack);
					expect(a.x + a.radius).toBeLessThanOrEqual(width + slack);
					expect(a.y + a.radius).toBeLessThanOrEqual(HEIGHT + slack);
					// A node whose centre is under another one can't be seen or pointed at.
					const covering = layout.nodes
						.slice(index + 1)
						.filter(
							(b) =>
								Math.hypot(a.x - b.x, a.y - b.y) <=
								Math.max(a.radius, b.radius),
						);
					expect(
						covering.map(({ id }) => id),
						`on ${a.id}`,
					).toEqual([]);
				}

				expect(layout.edges).toHaveLength(edges.length);
				for (const { source, target, x1, y1, x2, y2 } of layout.edges) {
					// An edge may end at the centre of a node or at its border.
					for (const [id, x, y] of [
						[source, x1, y1],
						[target, x2, y2],
					] as const) {
						const end = layout.nodes.find(
							(item) => item.id === id,
						)!;
						expect(
							Math.hypot(x - end.x, y - end.y),
						).toBeLessThanOrEqual(end.radius + slack);
					}
				}
			},
		);

		it.each([
			[0, 0],
			[0, HEIGHT],
			[WIDTH, 0],
		])(
			"gives only finite numbers for an area of %d by %d",
			(width, height) => {
				const layout = networkLayout(nodes, edges, width, height);

				const numbers = [
					...layout.nodes.flatMap(({ x, y, radius }) => [
						x,
						y,
						radius,
					]),
					...layout.edges.flatMap((item) => [
						item.x1,
						item.y1,
						item.x2,
						item.y2,
						item.width,
					]),
				];
				expect(numbers).toHaveLength(
					nodes.length * 3 + edges.length * 5,
				);
				expect(
					numbers.filter((number) => !Number.isFinite(number)),
				).toEqual([]);
				// A negative radius or width is an error in SVG.
				const sizes = [
					...layout.nodes.map(({ radius }) => radius),
					...layout.edges.map(({ width }) => width),
				];
				expect(sizes.filter((size) => size < 0)).toEqual([]);
			},
		);
	});
});

describe("placeLabels", () => {
	const CHART = { width: 200, height: 100 };
	const LABEL_HEIGHT = 10;

	const placed = (
		id: string,
		x: number,
		y: number,
		radius: number,
	): PlacedNode => ({ ...node(id, 1), x, y, radius });

	/** The side of its node that each placed label is centred on, by node id. */
	function sidesOf(
		nodes: PlacedNode[],
		widths: Record<string, number>,
		heights: Record<string, number>,
	): Record<string, string> {
		const labels = placeLabels(
			nodes,
			widths,
			heights,
			CHART.width,
			CHART.height,
		);
		return Object.fromEntries(
			Object.entries(labels).map(([id, { x, y }]) => {
				const { radius, ...item } = nodes.find(
					(other) => other.id === id,
				)!;
				// How far the centre of the label is from the centre of its node.
				const right = x + widths[id] / 2 - item.x;
				const down = y + heights[id] / 2 - item.y;
				const besideX = radius + widths[id] / 2;
				const besideY = radius + heights[id] / 2;
				if (right === 0 && down >= besideY) return [id, "below"];
				if (right === 0 && down <= -besideY) return [id, "above"];
				if (down === 0 && right >= besideX) return [id, "right"];
				if (down === 0 && right <= -besideX) return [id, "left"];
				return [id, `moved by ${right}, ${down}`];
			}),
		);
	}

	// Small nodes where the 40 by 10 label of a node with radius 10 at 100, 50 would go.
	const BELOW = [100, 66];
	const ABOVE = [100, 34];
	const RIGHT = [130, 50];
	const LEFT = [70, 50];

	it.each<[string, number[], number[][], string | undefined]>([
		["with room on every side", [100, 50, 10], [], "below"],
		["with a node below", [100, 50, 10], [BELOW], "above"],
		["with nodes below and above", [100, 50, 10], [BELOW, ABOVE], "right"],
		[
			"with room on the left only",
			[100, 50, 10],
			[BELOW, ABOVE, RIGHT],
			"left",
		],
		[
			"with nodes on every side",
			[100, 50, 10],
			[BELOW, ABOVE, RIGHT, LEFT],
			undefined,
		],
		[
			"with only the corner of a node below",
			[100, 50, 10],
			[[79, 61]],
			"above",
		],
		[
			"between nodes that it only touches at its sides",
			[100, 50, 10],
			[
				[78, 66],
				[122, 66],
			],
			"below",
		],
		[
			"between nodes that it only touches above and below",
			[100, 50, 10],
			[BELOW, ABOVE, [130, 43], [130, 57]],
			"right",
		],
		["near the bottom", [100, 85, 10], [], "above"],
		[
			"near the top, with a node below",
			[100, 15, 10],
			[[100, 31]],
			"right",
		],
		["near the left", [15, 50, 10], [], "right"],
		["near the right", [185, 50, 10], [], "left"],
		["that just fits at the left", [20, 50, 10], [], "below"],
		["that just fits at the right", [180, 50, 10], [], "below"],
		["that just fits at the top", [100, 5, 4], [[100, 15]], "right"],
		["that just fits at the bottom", [100, 95, 4], [[100, 85]], "right"],
	])("places a label %s", (_name, [x, y, radius], others, side) => {
		const nodes = [
			placed("a", x, y, radius),
			// These have no label sizes, so they only take up room.
			...others.map(([x, y], index) => placed(`other ${index}`, x, y, 2)),
		];

		expect(sidesOf(nodes, { a: 40 }, { a: LABEL_HEIGHT })).toEqual(
			side ? { a: side } : {},
		);
	});

	// Side by side, so that labels wider than 40 collide when both are below their nodes.
	const LARGE = placed("large", 80, 50, 10);
	const SMALL = placed("small", 120, 50, 8);
	const HEIGHTS = { large: LABEL_HEIGHT, small: LABEL_HEIGHT };

	describe.each([
		["large first", [LARGE, SMALL]],
		["small first", [SMALL, LARGE]],
	])("with the %s in the input", (_order, nodes) => {
		it.each<
			[
				string,
				Record<string, number>,
				Record<string, number>,
				Record<string, string>,
			]
		>([
			[
				"lets the largest node choose first when labels collide",
				{ large: 50, small: 50 },
				HEIGHTS,
				{ large: "below", small: "above" },
			],
			[
				"lets labels touch",
				{ large: 40, small: 40 },
				HEIGHTS,
				{ large: "below", small: "below" },
			],
			[
				"keeps no room for a label that fits nowhere",
				{ large: 300, small: 50 },
				HEIGHTS,
				{ small: "below" },
			],
			[
				"leaves out a label without a width",
				{ small: 50 },
				HEIGHTS,
				{ small: "below" },
			],
			[
				"leaves out a label without a height",
				{ large: 50, small: 50 },
				{ small: LABEL_HEIGHT },
				{ small: "below" },
			],
		])("%s", (_name, widths, heights, sides) => {
			expect(sidesOf(nodes, widths, heights)).toEqual(sides);
		});
	});
});
