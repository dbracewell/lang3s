import { describe, expect, it } from "vitest";
import { heatmapScale } from "#lib/components/charts/heatmap.ts";

describe("heatmapScale", () => {
	it.each<[string, number[], number, number, [number, number][]]>([
		[
			"from the lowest to the highest value, in any order",
			[30, 10, 50, 20],
			10,
			50,
			[
				[10, 0],
				[20, 0.25],
				[30, 0.5],
				[50, 1],
			],
		],
		["fully with one value", [7], 7, 7, [[7, 1]]],
		["fully when all values are equal", [3, 3, 3], 3, 3, [[3, 1]]],
	])("shades %s", (_name, values, min, max, shades) => {
		const scale = heatmapScale(values);

		expect(scale).toMatchObject({ min, max });
		for (const [value, shade] of shades) {
			expect(scale.shade(value), `${value}`).toBeCloseTo(shade, 10);
		}
	});

	it("has no NaN without values", () => {
		const scale = heatmapScale([]);

		expect(scale).toMatchObject({ min: 0, max: 0 });
		expect(scale.shade(0)).not.toBeNaN();
	});
});
