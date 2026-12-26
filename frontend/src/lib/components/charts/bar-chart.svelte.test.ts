import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { page, userEvent } from "vitest/browser";
import { render } from "vitest-browser-svelte";
import BarChart from "#lib/components/charts/bar-chart.svelte";
import type { BarChartItem } from "#lib/components/charts/bar-chart.ts";

const LIST_LABEL = "Top entities";
const LONG_LABEL =
	"The International Committee for the Standardisation of Extremely Long Organisation Names";

// Tailwind is not loaded in component tests. These are the rules that place the bars over the rows.
const POSITIONING_CSS = `
	ul { margin: 0; padding: 0; }
	.relative { position: relative; }
	.absolute { position: absolute; }
	.top-0 { top: 0; }
	.inset-x-2 { inset-inline: 0.5rem; }
	.pointer-events-none { pointer-events: none; }
`;

async function renderChart(items: BarChartItem[]) {
	const { container } = await render(BarChart, { items, label: LIST_LABEL });
	// LayerChart sizes itself from its parent.
	container.style.width = "360px";
	return container;
}

const list = () => page.getByRole("list", { name: LIST_LABEL, exact: true });
const rows = () => list().getByRole("listitem");

function bars(container: Element): Element[] {
	return [...container.querySelectorAll('[data-slot="bar-chart-bar"]')];
}

function legend(container: Element): Element | null {
	return container.querySelector('[data-slot="bar-chart-legend"]');
}

function tooltipText(): string {
	return (
		document.querySelector('[data-slot="tooltip-content"]')?.textContent ??
		""
	);
}

/** Bar widths as a fraction of the first bar's, to two decimals. */
function widthRatios(container: Element): number[] {
	const widths = bars(container).map(
		(bar) => bar.getBoundingClientRect().width,
	);
	return widths.map((width) => Math.round((width / widths[0]) * 100) / 100);
}

/** Bar widths as a fraction of the chart's full width, to two decimals. */
function widthFractions(container: Element): number[] {
	return bars(container).map((bar) => {
		const chart = bar.closest('[aria-hidden="true"]')!;
		const fraction =
			bar.getBoundingClientRect().width /
			chart.getBoundingClientRect().width;
		return Math.round(fraction * 100) / 100;
	});
}

/** Every bar that leaves its own row or touches that row's text, allowing for subpixel rounding. */
function layoutProblems(container: Element): string[] {
	const rowElements = rows().elements();
	const barElements = bars(container);
	if (rowElements.length !== barElements.length) {
		return [`${rowElements.length} rows, ${barElements.length} bars`];
	}
	return rowElements.flatMap((element, index) => {
		const row = element.getBoundingClientRect();
		const bar = barElements[index].getBoundingClientRect();
		const textBottom = Math.max(
			...[...element.querySelectorAll("span")].map(
				(span) => span.getBoundingClientRect().bottom,
			),
		);
		const inside =
			bar.top >= row.top - 0.5 &&
			bar.bottom <= row.bottom + 0.5 &&
			bar.left >= row.left - 0.5 &&
			bar.right <= row.right + 0.5;
		return [
			...(inside ? [] : [`bar ${index} is outside its row`]),
			...(textBottom <= bar.top + 0.5
				? []
				: [`text ${index} overlaps its bar`]),
		];
	});
}

beforeAll(() => {
	const style = document.createElement("style");
	style.textContent = POSITIONING_CSS;
	document.head.append(style);
});

afterEach(() => {
	document.documentElement.removeAttribute("style");
});

describe("BarChart rows and bars", () => {
	it("draws one bar and one labelled row per item, in the order given", async () => {
		// Neither sorted by value nor by label, and with a repeated label.
		const container = await renderChart([
			{ id: "a", label: "Paris", value: 1200 },
			{ id: "b", label: "Berlin", value: 1234567 },
			{ id: "c", label: "Paris", value: 45000 },
		]);

		await expect.element(list()).toBeVisible();
		const expected = [
			["Paris", "1,200"],
			["Berlin", "1,234,567"],
			["Paris", "45,000"],
		];
		expect(rows().elements()).toHaveLength(expected.length);
		for (const [index, [label, value]] of expected.entries()) {
			const row = rows().nth(index);
			await expect
				.element(row.getByText(label, { exact: true }))
				.toBeVisible();
			await expect
				.element(row.getByText(value, { exact: true }))
				.toBeVisible();
		}

		await expect.poll(() => layoutProblems(container)).toEqual([]);
	});

	it.each(["before", "after"])(
		"keeps each bar in its row and clear of the text when the root font size grows %s rendering",
		async (when) => {
			const enlarge = () => {
				document.documentElement.style.fontSize = "32px";
			};
			if (when === "before") enlarge();
			// Links, because without Tailwind a button does not inherit the font size.
			const container = await renderChart([
				{ id: "a", label: "Paris", value: 3, href: "/a" },
				{ id: "b", label: "Berlin", value: 2, href: "/b" },
				{ id: "c", label: "Rome", value: 1, href: "/c" },
			]);
			if (when === "after") {
				await expect.poll(() => layoutProblems(container)).toEqual([]);
				enlarge();
			}

			await expect.poll(() => layoutProblems(container)).toEqual([]);
		},
	);

	it("follows changes to the items", async () => {
		const paris = { id: "a", label: "Paris", value: 100 };
		const berlin = { id: "b", label: "Berlin", value: 50 };
		const ada = { id: "c", label: "Ada", value: 200, group: "Person" };
		const steps: [BarChartItem[], number[], string | undefined][] = [
			[[paris, berlin], [1, 0.5], undefined],
			[[berlin, paris], [0.5, 1], undefined],
			[[berlin, paris, ada], [0.25, 0.5, 1], "Person"],
			[[], [], undefined],
			[[berlin], [1], undefined],
		];
		const { container, rerender } = await render(BarChart, {
			items: [],
			label: LIST_LABEL,
		});
		container.style.width = "360px";

		for (const [items, fractions, legendText] of steps) {
			await rerender({ items, label: LIST_LABEL });

			await expect
				.poll(() => widthFractions(container))
				.toEqual(fractions);
			await expect.poll(() => layoutProblems(container)).toEqual([]);
			const rowTexts = rows()
				.elements()
				.map((row) => row.textContent?.replace(/\s+/g, " ").trim());
			expect(rowTexts).toEqual(
				items.map(({ label, value }) => `${label} ${value}`),
			);
			expect(legend(container)?.textContent?.trim()).toBe(legendText);
		}
	});

	it("keeps the bars out of the accessibility tree", async () => {
		const container = await renderChart([
			{ id: "a", label: "Paris", value: 2 },
			{ id: "b", label: "Berlin", value: 1 },
		]);

		await expect.poll(() => bars(container)).toHaveLength(2);
		for (const bar of bars(container)) {
			expect(bar.closest('[aria-hidden="true"]')).not.toBeNull();
		}
	});

	it.each<[string, number[], number[]]>([
		["proportional values", [100, 50, 25], [1, 0.5, 0.25]],
		["a smallest value far from zero", [1000, 990, 900], [1, 0.99, 0.9]],
		["a zero among other values", [50, 0, 100], [1, 0, 2]],
	])("starts bar lengths at zero for %s", async (_name, values, ratios) => {
		const container = await renderChart(
			values.map((value, index) => ({
				id: String(index),
				label: `Item ${index}`,
				value,
			})),
		);

		await expect.poll(() => widthRatios(container)).toEqual(ratios);
	});

	it("draws a visible bar for a single item", async () => {
		const container = await renderChart([
			{ id: "a", label: "Paris", value: 7 },
		]);

		await expect
			.poll(() => bars(container)[0]?.getBoundingClientRect().width ?? 0)
			.toBeGreaterThan(50);
		expect(rows().elements()).toHaveLength(1);
	});

	it.each([
		["every value is zero", 3],
		["there are no items", 0],
	])("renders without a visible bar when %s", async (_name, count) => {
		const container = await renderChart(
			Array.from({ length: count }, (_, index) => ({
				id: String(index),
				label: `Item ${index}`,
				value: 0,
			})),
		);

		await expect.element(list()).toBeInTheDocument();
		expect(rows().elements()).toHaveLength(count);
		for (const row of rows().all()) {
			await expect
				.element(row.getByText("0", { exact: true }))
				.toBeVisible();
		}
		await expect
			.poll(() =>
				bars(container).every(
					(bar) => bar.getBoundingClientRect().width < 1,
				),
			)
			.toBe(true);
	});
});

describe("BarChart tooltip and keyboard use", () => {
	it.each([
		["a linked", "/entities/1"],
		["an unlinked", undefined],
	])(
		"truncates %s long label and shows it in full on hover",
		async (_name, href) => {
			await renderChart([
				{ id: "a", label: LONG_LABEL, value: 1234, href },
			]);

			const label = rows().getByText(LONG_LABEL, { exact: true });
			await expect.element(label).toHaveClass("truncate");
			expect(tooltipText()).toBe("");

			await label.hover();

			await expect.poll(tooltipText).toContain(LONG_LABEL);
			expect(tooltipText()).toContain("1,234");
		},
	);

	it("tabs through every row, showing its tooltip, with links only for items with an href", async () => {
		const items: BarChartItem[] = [
			{ id: "a", label: `${LONG_LABEL} A`, value: 3000, href: "/a" },
			{ id: "b", label: `${LONG_LABEL} B`, value: 2000 },
			{ id: "c", label: `${LONG_LABEL} C`, value: 1000, href: "/c" },
			{ id: "d", label: `${LONG_LABEL} D`, value: 500, href: "" },
		];
		await renderChart(items);
		await expect.element(list()).toBeVisible();
		expect(tooltipText()).toBe("");

		for (const [index, item] of items.entries()) {
			await userEvent.keyboard("{Tab}");

			const row = rows().nth(index).element();
			expect(row.contains(document.activeElement)).toBe(true);
			expect(document.activeElement?.getAttribute("href") ?? null).toBe(
				item.href || null,
			);
			expect(row.querySelectorAll("a")).toHaveLength(item.href ? 1 : 0);
			await expect.poll(tooltipText).toContain(item.label);
			expect(tooltipText()).toContain(item.value.toLocaleString());
		}
	});

	it("opens a linked item with Enter", async () => {
		await renderChart([
			{ id: "a", label: "Paris", value: 1, href: "/entities/1" },
		]);
		await expect.element(rows().getByRole("link")).toBeVisible();
		// Stop the test page from navigating, but record what would have opened.
		const opened = vi.fn();
		const onClick = (event: MouseEvent) => {
			const link = (event.target as Element).closest("a");
			opened(link?.getAttribute("href"), event.defaultPrevented);
			event.preventDefault();
		};
		window.addEventListener("click", onClick);

		try {
			await userEvent.keyboard("{Tab}");
			await userEvent.keyboard("{Enter}");
		} finally {
			window.removeEventListener("click", onClick);
		}

		expect(opened.mock.calls).toEqual([["/entities/1", false]]);
	});
});

describe("BarChart groups", () => {
	const groupedItems: BarChartItem[] = [
		{ id: "a", label: "Paris", value: 3, group: "Place" },
		{ id: "b", label: "Ada", value: 2, group: "Person" },
		{ id: "c", label: "Berlin", value: 1, group: "Place" },
	];

	it("names each group in the tooltip and once in a legend outside the list", async () => {
		const container = await renderChart(groupedItems);

		await expect.element(list()).toBeVisible();
		const legendElement = legend(container);
		expect(legendElement?.textContent?.match(/Place|Person/g)).toEqual([
			"Place",
			"Person",
		]);
		expect(list().element().contains(legendElement)).toBe(false);

		await rows().getByText("Ada", { exact: true }).hover();
		await expect.poll(tooltipText).toContain("Ada");
		expect(tooltipText()).toContain("Person");
	});

	it("draws bars and legend swatches in the same theme colours", async () => {
		const [first, second] = ["rgb(1, 2, 3)", "rgb(4, 5, 6)"];
		document.documentElement.style.setProperty("--chart-1", first);
		document.documentElement.style.setProperty("--chart-2", second);
		const container = await renderChart(groupedItems);

		await expect
			.poll(() =>
				bars(container).map((bar) => getComputedStyle(bar).fill),
			)
			.toEqual([first, second, first]);
		const swatches = [...(legend(container)?.querySelectorAll("*") ?? [])]
			.flatMap((element) => {
				const style = getComputedStyle(element);
				return [style.backgroundColor, style.fill];
			})
			.filter((color) => color === first || color === second);
		expect([...new Set(swatches)]).toEqual([first, second]);
	});

	it.each([undefined, ""])(
		"has no legend or tooltip group line when the only group is %j",
		async (group) => {
			const container = await renderChart([
				{ id: "a", label: "Paris", value: 1, group },
			]);

			await rows().getByText("Paris", { exact: true }).hover();
			await expect.poll(tooltipText).toContain("Paris");
			expect(
				document.querySelector(
					'[data-slot="tooltip-content"] span:empty',
				),
			).toBeNull();
			expect(legend(container)).toBeNull();
		},
	);
});

describe("BarChart untrusted text", () => {
	it("shows markup literally in the list, legend and tooltip and creates no element", async () => {
		const label = '</style><img src="x" alt="evil-label">';
		const group = '</style><img src="x" alt="evil-group">';
		const container = await renderChart([
			{
				id: "a",
				label,
				value: 1,
				group,
				color: 'red;}</style><img src="x" alt="evil-color">',
			},
		]);

		const labelElement = rows().getByText(label, { exact: true });
		await expect.element(labelElement).toBeVisible();
		expect(legend(container)?.textContent).toContain(group);

		await labelElement.hover();
		await expect.poll(tooltipText).toContain(label);
		expect(tooltipText()).toContain(group);

		expect(document.querySelector('img[alt^="evil"]')).toBeNull();
		const styles = [...document.querySelectorAll("style")]
			.map((style) => style.textContent)
			.join("\n");
		expect(styles).not.toContain("evil-");
	});
});
