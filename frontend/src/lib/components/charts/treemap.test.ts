import { describe, expect, it } from "vitest";
import {
	treemapCells,
	type TreemapNode,
} from "#lib/components/charts/treemap.ts";

const WIDTH = 640;
const HEIGHT = 320;

function node(
	id: string,
	parentId: string | null,
	value: number,
	extra: Partial<TreemapNode> = {},
): TreemapNode {
	return { id, parentId, label: `Label ${id}`, value, ...extra };
}

// Organization and Company have values of their own; Entity and Physical only group others.
const NODES: TreemapNode[] = [
	node("e", null, 0, { label: "Entity" }),
	node("o", "e", 30, { label: "Organization", color: "red", href: "/o" }),
	node("c", "o", 50, { label: "Company", color: "blue", href: "/c" }),
	node("b", "c", 7, { label: "Bank" }),
	node("p", "e", 0, { label: "Physical", color: "green", href: "/p" }),
	node("h", "p", 12, { label: "Person" }),
];

const cellsOf = (nodes: TreemapNode[]) => treemapCells(nodes, WIDTH, HEIGHT);

/** What the cells say, by label, without their positions or ids. */
const contentOf = (nodes: TreemapNode[]) =>
	Object.fromEntries(
		cellsOf(nodes).map(({ label, value, color, href, parents }) => [
			label,
			{ value, color, href, parents },
		]),
	);

describe("treemapCells content", () => {
	it("makes one cell per node with a value, and a general cell for a parent's own value", () => {
		expect(contentOf(NODES)).toEqual({
			"Organization (general)": {
				value: 30,
				color: "red",
				href: "/o",
				parents: ["Entity"],
			},
			"Company (general)": {
				value: 50,
				color: "blue",
				href: "/c",
				parents: ["Entity", "Organization"],
			},
			Bank: {
				value: 7,
				color: undefined,
				href: undefined,
				parents: ["Entity", "Organization", "Company"],
			},
			Person: {
				value: 12,
				color: undefined,
				href: undefined,
				parents: ["Entity", "Physical"],
			},
		});
		expect(new Set(cellsOf(NODES).map(({ id }) => id)).size).toBe(4);
	});

	it("leaves the label alone when no descendant has a value", () => {
		expect(
			contentOf([
				node("o", null, 3, { label: "Organization" }),
				node("c", "o", 0),
				node("b", "c", 0),
			]),
		).toEqual({ Organization: { value: 3, parents: [] } });
	});

	it("makes a general cell when only a deeper descendant has a value", () => {
		expect(
			contentOf([
				node("o", null, 3, { label: "Organization" }),
				node("c", "o", 0, { label: "Company" }),
				node("b", "c", 1, { label: "Bank" }),
			]),
		).toEqual({
			"Organization (general)": { value: 3, parents: [] },
			Bank: { value: 1, parents: ["Organization", "Company"] },
		});
	});
});

describe("treemapCells order", () => {
	it("puts the largest group first, and the largest cell first inside each group", () => {
		const nodes = [
			node("small", null, 0),
			node("small-low", "small", 2),
			node("small-high", "small", 9),
			node("large", null, 20, { label: "Large" }),
			node("large-low", "large", 5),
			node("large-high", "large", 40),
			node("middle", null, 30),
		];

		expect(cellsOf(nodes).map(({ label }) => label)).toEqual([
			"Label large-high",
			"Large (general)",
			"Label large-low",
			"Label middle",
			"Label small-high",
			"Label small-low",
		]);
	});
});

describe("treemapCells layout", () => {
	it.each<[string, TreemapNode[]]>([
		["a tree with parents that have values", NODES],
		["a single node", [node("a", null, 5)]],
		[
			"nodes without a common parent",
			[node("a", null, 5), node("b", null, 3), node("c", null, 1)],
		],
		[
			"very different values",
			[
				node("r", null, 0),
				node("a", "r", 1_000_000),
				node("b", "r", 1),
				node("c", "r", 40),
			],
		],
		[
			"many nodes in unequal branches",
			[
				node("r", null, 9),
				...Array.from({ length: 40 }, (_, index) =>
					node(
						String(index),
						index < 4 ? "r" : String(index % 4),
						(index * 7) % 11,
					),
				),
			],
		],
	])(
		"fills the whole area in proportion to the values of %s",
		(_name, nodes) => {
			const cells = cellsOf(nodes);
			const total = nodes.reduce((sum, { value }) => sum + value, 0);

			// No value is lost, and each has exactly its share of the area.
			expect(cells.map(({ value }) => value).sort()).toEqual(
				nodes
					.map(({ value }) => value)
					.filter((value) => value > 0)
					.sort(),
			);
			for (const { value, width, height } of cells) {
				const share = (width * height) / (WIDTH * HEIGHT);
				expect(share / (value / total)).toBeCloseTo(1, 6);
			}

			// Those shares add up to the area, so cells inside it that don't overlap leave no gap.
			const slack = 1e-6;
			for (const [index, a] of cells.entries()) {
				expect(a.x).toBeGreaterThanOrEqual(-slack);
				expect(a.y).toBeGreaterThanOrEqual(-slack);
				expect(a.x + a.width).toBeLessThanOrEqual(WIDTH + slack);
				expect(a.y + a.height).toBeLessThanOrEqual(HEIGHT + slack);
				const overlapping = cells
					.slice(index + 1)
					.filter(
						(b) =>
							Math.min(a.x + a.width, b.x + b.width) -
								Math.max(a.x, b.x) >
								slack &&
							Math.min(a.y + a.height, b.y + b.height) -
								Math.max(a.y, b.y) >
								slack,
					);
				expect(overlapping).toEqual([]);
			}
		},
	);

	it.each<[string, TreemapNode[]]>([
		["there are no nodes", []],
		["no node has a value", [node("a", null, 0), node("b", "a", 0)]],
	])("has no cells when %s", (_name, nodes) => {
		expect(cellsOf(nodes)).toEqual([]);
	});

	it.each([
		[0, 0],
		[0, HEIGHT],
		[WIDTH, 0],
	])("gives only finite numbers for an area of %d by %d", (width, height) => {
		const numbers = treemapCells(NODES, width, height).flatMap((cell) => [
			cell.x,
			cell.y,
			cell.width,
			cell.height,
		]);
		expect(numbers.filter((number) => !Number.isFinite(number))).toEqual(
			[],
		);
	});
});
