import type { AnnotationCooccurrenceRow } from "#lib/clients/core/types.gen.ts";

export type CooccurrenceMatrix = {
	/** The items, ordered by total co-occurrence count descending, then by plain `<` comparison. */
	items: string[];
	/** The count of the pair, in either order, or `undefined` when the pair is not in the response. */
	count: (a: string, b: string) => number | undefined;
};

/** Builds a symmetric co-occurrence matrix from the response rows. */
export function buildCooccurrenceMatrix(
	rows: readonly AnnotationCooccurrenceRow[],
): CooccurrenceMatrix {
	const totals = new Map<string, number>();
	const counts = new Map<string, Map<string, number>>();

	const add = (a: string, b: string, count: number) => {
		totals.set(a, (totals.get(a) ?? 0) + count);
		const row = counts.get(a) ?? new Map<string, number>();
		row.set(b, count);
		counts.set(a, row);
	};

	for (const { item_a, item_b, count } of rows) {
		add(item_a, item_b, count);
		add(item_b, item_a, count);
	}

	// Array.prototype.sort is stable: sort by name first (plain code-unit order, as `<`), then by total.
	const items = [...totals.keys()]
		.sort()
		.sort((a, b) => totals.get(b)! - totals.get(a)!);

	return {
		items,
		count: (a, b) => counts.get(a)?.get(b),
	};
}
