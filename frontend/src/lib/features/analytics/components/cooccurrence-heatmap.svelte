<script lang="ts">
	import type { AnnotationCooccurrenceRow } from "#lib/clients/core/types.gen.ts";
	import { buildCooccurrenceMatrix } from "#lib/features/analytics/cooccurrence.ts";

	let { rows }: { rows: AnnotationCooccurrenceRow[] } = $props();

	const matrix = $derived(buildCooccurrenceMatrix(rows));
	const maxCount = $derived(
		rows.reduce((max, row) => Math.max(max, row.count), 1),
	);

	/** Shade percent for a count: stronger for larger counts, from 15% to 100% of the primary color. */
	function percent(count: number): number {
		return Math.round(15 + (85 * count) / maxCount);
	}
</script>

<div class="overflow-auto">
	<table class="border-collapse text-sm">
		<caption class="sr-only">Co-occurrence heatmap</caption>
		<thead>
			<tr>
				<th aria-hidden="true"></th>
				{#each matrix.items as item (item)}
					<th
						scope="col"
						class="max-w-32 truncate px-2 py-1 text-left font-medium"
						title={item}
					>
						{item}
					</th>
				{/each}
			</tr>
		</thead>
		<tbody>
			{#each matrix.items as rowItem (rowItem)}
				<tr>
					<th
						scope="row"
						class="max-w-48 truncate px-2 py-1 text-left font-medium"
						title={rowItem}
					>
						{rowItem}
					</th>
					{#each matrix.items as columnItem (columnItem)}
						{@const count = matrix.count(rowItem, columnItem)}
						{#if count === undefined}
							<td class="size-10 border border-border px-1"></td>
						{:else}
							{@const shade = percent(count)}
							<td
								class={[
									"size-10 border border-border px-1 text-center tabular-nums",
									shade >= 60
										? "text-primary-foreground"
										: "text-foreground",
								]}
								style={`background-color: color-mix(in oklch, var(--primary) ${shade}%, transparent)`}
								aria-label={`${rowItem} and ${columnItem}: ${count}`}
								title={`${rowItem} and ${columnItem}: ${count}`}
							>
								{count}
							</td>
						{/if}
					{/each}
				</tr>
			{/each}
		</tbody>
	</table>
</div>

<table class="sr-only">
	<caption>Co-occurrence counts</caption>
	<thead>
		<tr>
			<th scope="col">Item A</th>
			<th scope="col">Item B</th>
			<th scope="col">Count</th>
		</tr>
	</thead>
	<tbody>
		{#each rows as row, index (index)}
			<tr>
				<td>{row.item_a}</td>
				<td>{row.item_b}</td>
				<td>{row.count}</td>
			</tr>
		{/each}
	</tbody>
</table>
