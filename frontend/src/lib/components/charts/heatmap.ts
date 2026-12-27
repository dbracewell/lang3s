export type HeatmapAxisItem = {
	/** Unique within its axis. */
	id: string;
	label: string;
};

/** The value of one row and column. An empty `href` counts as not given. */
export type HeatmapCell = {
	/** The `id` of its row. */
	row: string;
	/** The `id` of its column. */
	column: string;
	/** Must be finite. */
	value: number;
	href?: string;
};

export type HeatmapScale = {
	min: number;
	max: number;
	/** How strongly to shade `value`, from 0 for the lowest value to 1 for the highest. */
	shade: (value: number) => number;
};

/** A linear scale over `values`. When all values are equal, they get the strongest shade. */
export function heatmapScale(values: number[]): HeatmapScale {
	const [min, max] =
		values.length > 0 ? [Math.min(...values), Math.max(...values)] : [0, 0];
	return {
		min,
		max,
		shade: (value) => (max > min ? (value - min) / (max - min) : 1),
	};
}
