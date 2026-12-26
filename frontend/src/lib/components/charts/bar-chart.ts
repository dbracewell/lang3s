/** An empty `color`, `group` or `href` counts as not given. */
export type BarChartItem = {
	/** Unique within the chart. */
	id: string;
	label: string;
	/** Must be finite and not negative. */
	value: number;
	/** Any CSS colour. Defaults to a theme colour chosen by `group`. */
	color?: string;
	group?: string;
	href?: string;
};

/** The theme defines `--chart-1` to `--chart-5`. */
const THEME_COLOR_COUNT = 5;

/** The colour of each item's bar, in item order. */
export function barColors(items: BarChartItem[]): string[] {
	const groups = [...new Set(items.flatMap(({ group }) => group || []))];
	return items.map(({ color, group }) => {
		const index = group ? groups.indexOf(group) : 0;
		return color || `var(--chart-${(index % THEME_COLOR_COUNT) + 1})`;
	});
}

/** One entry per group, in order of appearance, with the colour of the group's first bar. */
export function legendEntries(
	items: BarChartItem[],
): { group: string; color: string }[] {
	const colors = barColors(items);
	const colorByGroup = new Map<string, string>();
	items.forEach(({ group }, index) => {
		if (group && !colorByGroup.has(group)) {
			colorByGroup.set(group, colors[index]);
		}
	});
	return [...colorByGroup].map(([group, color]) => ({ group, color }));
}
