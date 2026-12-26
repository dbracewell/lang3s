import { describe, expect, it } from "vitest";
import {
	barColors,
	legendEntries,
	type BarChartItem,
} from "#lib/components/charts/bar-chart.ts";

function item(id: string, extra: Partial<BarChartItem> = {}): BarChartItem {
	return { id, label: `Label ${id}`, value: 1, ...extra };
}

const grouped = (...groups: string[]) =>
	groups.map((group, index) => item(String(index), { group }));

describe("barColors", () => {
	it.each<[string, BarChartItem[], string[]]>([
		["no items", [], []],
		[
			"ungrouped items share the first theme colour",
			[item("a"), item("b")],
			["var(--chart-1)", "var(--chart-1)"],
		],
		[
			"groups take theme colours in first-appearance order",
			grouped("Person", "Place", "Person", "Event"),
			[
				"var(--chart-1)",
				"var(--chart-2)",
				"var(--chart-1)",
				"var(--chart-3)",
			],
		],
		[
			"the sixth group wraps to the first theme colour",
			grouped("A", "B", "C", "D", "E", "F", "G"),
			[
				"var(--chart-1)",
				"var(--chart-2)",
				"var(--chart-3)",
				"var(--chart-4)",
				"var(--chart-5)",
				"var(--chart-1)",
				"var(--chart-2)",
			],
		],
		[
			"an item's own colour wins with or without a group",
			[
				item("a", { color: "red" }),
				item("b", { group: "Person", color: "blue" }),
				item("c", { group: "Person" }),
			],
			["red", "blue", "var(--chart-1)"],
		],
		[
			"an empty colour falls back to the theme colour",
			[
				item("a", { group: "Person", color: "" }),
				item("b", { group: "Place", color: "" }),
				item("c", { color: "" }),
			],
			["var(--chart-1)", "var(--chart-2)", "var(--chart-1)"],
		],
		[
			"an empty group counts as ungrouped and takes no theme colour",
			grouped("", "Person", "", "Place"),
			[
				"var(--chart-1)",
				"var(--chart-1)",
				"var(--chart-1)",
				"var(--chart-2)",
			],
		],
	])("%s", (_name, items, expected) => {
		expect(barColors(items)).toEqual(expected);
	});
});

describe("legendEntries", () => {
	it.each<[string, BarChartItem[], { group: string; color: string }[]]>([
		["no items", [], []],
		["no groups", [item("a"), item("b", { color: "red" })], []],
		[
			"one entry per group in first-appearance order, skipping ungrouped items",
			[item("x"), ...grouped("Place", "Person", "Place")],
			[
				{ group: "Place", color: "var(--chart-1)" },
				{ group: "Person", color: "var(--chart-2)" },
			],
		],
		[
			"a group uses the colour of its first item",
			[
				item("a", { group: "Person", color: "red" }),
				item("b", { group: "Person", color: "blue" }),
			],
			[{ group: "Person", color: "red" }],
		],
		["an empty group is not a group", grouped("", ""), []],
	])("%s", (_name, items, expected) => {
		expect(legendEntries(items)).toEqual(expected);
	});
});
