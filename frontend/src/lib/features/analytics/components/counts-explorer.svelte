<script lang="ts">
	import { client } from "#lib/api.ts";
	import { analyticsCountsOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type { AnalyticsCountsData } from "#lib/clients/core/types.gen.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Label } from "#lib/components/ui/label/index.ts";
	import * as NativeSelect from "#lib/components/ui/native-select/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import * as Table from "#lib/components/ui/table/index.ts";
	import CategoryAxisControls, {
		axisSelection,
		newAxis,
	} from "#lib/features/analytics/components/category-axis-controls.svelte";
	import {
		CATEGORY_UNITS,
		fallbackUnit,
		UNIT_OPTIONS,
		type CountsUnit,
	} from "#lib/features/analytics/schemas.ts";
	import { isNotFoundError } from "#lib/features/common/errors.ts";
	import { createQuery } from "@tanstack/svelte-query";

	type CountsQuery = AnalyticsCountsData["query"];

	let axis = $state(newAxis());
	let unit = $state<CountsUnit>("mention");
	let cursor = $state(1);

	const allowedUnits = $derived(CATEGORY_UNITS[axis.category]);
	const selection = $derived(axisSelection(axis));

	// The request for the current choices, or `null` while they are incomplete or invalid.
	const request = $derived.by((): CountsQuery | null =>
		selection.status === "ready"
			? {
					category: axis.category,
					unit,
					...(selection.key ? { key: selection.key } : {}),
					...(selection.nodes ? { nodes: selection.nodes } : {}),
					...(selection.show ? { show: selection.show } : {}),
					cursor,
				}
			: null,
	);

	function onAxisChange() {
		unit = fallbackUnit(axis.category, unit);
		cursor = 1;
	}

	function setUnit(value: CountsUnit) {
		unit = value;
		cursor = 1;
	}

	const countsQuery = createQuery(() => ({
		...analyticsCountsOptions({
			client,
			query: request ?? { category: axis.category, unit },
		}),
		enabled: request !== null,
	}));
</script>

<div class="flex flex-col gap-4">
	<CategoryAxisControls
		bind:axis
		idPrefix="counts"
		onchange={onAxisChange}
	>
		{#snippet afterCategory()}
			<div class="flex flex-col gap-1">
				<Label for="counts-unit">Unit</Label>
				<NativeSelect.Root
					id="counts-unit"
					bind:value={() => unit, setUnit}
				>
					{#each UNIT_OPTIONS as option (option.value)}
						<NativeSelect.Option
							value={option.value}
							disabled={!allowedUnits.includes(option.value)}
							>{option.label}</NativeSelect.Option
						>
					{/each}
				</NativeSelect.Root>
			</div>
		{/snippet}
	</CategoryAxisControls>

	{#if request === null}
		<p class="text-sm text-muted-foreground">
			{#if selection.status === "needs-key"}
				Choose a key to see counts.
			{:else if selection.status === "invalid-path"}
				Fix the invalid node path to see counts.
			{:else}
				Enter one or more node paths to see counts.
			{/if}
		</p>
	{:else if countsQuery.isPending}
		<Spinner />
	{:else if countsQuery.isError}
		<p
			role="alert"
			class="text-sm text-destructive"
		>
			{isNotFoundError(countsQuery.error)
				? "No ontology node or metadata key has that name."
				: "Failed to load counts."}
		</p>
	{:else if countsQuery.data.items.length === 0}
		<p class="text-sm text-muted-foreground">No results.</p>
	{:else}
		{@const data = countsQuery.data}
		<Table.Root>
			<Table.Header>
				<Table.Row>
					<Table.Head scope="col">label</Table.Head>
					<Table.Head scope="col">item</Table.Head>
					<Table.Head scope="col">count</Table.Head>
				</Table.Row>
			</Table.Header>
			<Table.Body>
				{#each data.items as row (row.item)}
					<Table.Row>
						<Table.Cell>{row.label}</Table.Cell>
						<Table.Cell
							>{request.category === "topic" ||
							row.item === row.label
								? ""
								: row.item}</Table.Cell
						>
						<Table.Cell>{row.count}</Table.Cell>
					</Table.Row>
				{/each}
			</Table.Body>
		</Table.Root>
		<div class="flex items-center gap-4">
			<Button
				variant="outline"
				disabled={data.previous_cursor == null}
				onclick={() => (cursor = data.previous_cursor ?? 1)}
				>Previous</Button
			>
			<span class="text-sm">
				Page {request.cursor} of {data.total_pages}
			</span>
			<Button
				variant="outline"
				disabled={data.next_cursor == null}
				onclick={() => (cursor = data.next_cursor ?? cursor)}
				>Next</Button
			>
		</div>
	{/if}
</div>
