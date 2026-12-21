<script lang="ts">
	import { client } from "#lib/api.ts";
	import { entityCoOccurrenceOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import { createQuery } from "@tanstack/svelte-query";

	const coOccQuery = createQuery(() => ({
		...entityCoOccurrenceOptions({
			client,
			query: {
				nodes: ["ALL.Entity"],
			},
		}),
	}));
</script>

{#if coOccQuery.data === undefined}
	<p>Loading...</p>
{:else if coOccQuery.data.items.length === 0}
	<p>No results found.</p>
{:else}
	<table class="table-striped table-hover table">
		<thead>
			<tr>
				<th>Term A</th>
				<th>Value A</th>
				<th>Term B</th>
				<th>Value B</th>
				<th>Co-occurrence Count</th>
				<th>NPMI</th>
			</tr>
		</thead>
		<tbody>
			{#each coOccQuery.data.items as item, idx (idx)}
				<tr>
					<td>{item.term_a}</td>
					<td>{item.value_a}</td>
					<td>{item.term_b}</td>
					<td>{item.value_b}</td>
					<td>{item.count}</td>
					<td>{item.npmi}</td>
				</tr>
			{/each}
		</tbody>
	</table>
{/if}
