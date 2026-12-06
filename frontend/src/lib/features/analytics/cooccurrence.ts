import type { CooccurrenceCell } from "#lib/clients/core/types.gen.ts";

/** Looks up the count of the cell at a row item and a column item; a missing cell counts 0. */
export function buildCellLookup(
	cells: readonly CooccurrenceCell[],
): (row: string, column: string) => number {
	const counts = new Map<string, Map<string, number>>();
	for (const { row, column, count } of cells) {
		const byColumn = counts.get(row) ?? new Map<string, number>();
		byColumn.set(column, count);
		counts.set(row, byColumn);
	}
	return (row, column) => counts.get(row)?.get(column) ?? 0;
}
