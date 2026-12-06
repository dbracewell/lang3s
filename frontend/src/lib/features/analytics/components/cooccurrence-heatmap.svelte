<script lang="ts">
	import type {
		CooccurrenceCell,
		CountItem,
	} from "#lib/clients/core/types.gen.ts";
	import { buildCellLookup } from "#lib/features/analytics/cooccurrence.ts";

	let {
		rows,
		columns,
		cells,
	}: { rows: CountItem[]; columns: CountItem[]; cells: CooccurrenceCell[] } =
		$props();

	const count = $derived(buildCellLookup(cells));
	const maxCount = $derived(
		cells.reduce((max, cell) => Math.max(max, cell.count), 1),
	);

	/** Shade percent for a count: stronger for larger counts, from 15% to 100% of the primary color. */
	function percent(value: number): number {
		return Math.round(15 + (85 * value) / maxCount);
	}
</script>

<div class="overflow-auto">
	<table class="border-collapse text-sm">
		<caption class="sr-only">Co-occurrence heatmap</caption>
		<thead>
			<tr>
				<td aria-hidden="true"></td>
				{#each columns as column (column.item)}
					<th
						scope="col"
						class="max-w-32 truncate px-2 py-1 text-left font-medium"
						title={column.label}
					>
						{column.label}
					</th>
				{/each}
			</tr>
		</thead>
		<tbody>
			{#each rows as row (row.item)}
				<tr>
					<th
						scope="row"
						class="max-w-48 truncate px-2 py-1 text-left font-medium"
						title={row.label}
					>
						{row.label}
					</th>
					{#each columns as column (column.item)}
						{@const value = count(row.item, column.item)}
						{@const shade = value > 0 ? percent(value) : 0}
						<td
							class={[
								"size-10 border border-border px-1 text-center tabular-nums",
								shade >= 60
									? "text-primary-foreground"
									: "text-foreground",
							]}
							style={value > 0
								? `background-color: color-mix(in oklch, var(--primary) ${shade}%, transparent)`
								: undefined}
							title={`${row.label} and ${column.label}: ${value}`}
						>
							{value}
						</td>
					{/each}
				</tr>
			{/each}
		</tbody>
	</table>
</div>
