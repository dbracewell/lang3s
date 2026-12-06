<script lang="ts">
	import { client } from "#lib/api.ts";
	import { analyticsCooccurrenceOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type { AnalyticsCooccurrenceData } from "#lib/clients/core/types.gen.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import { Label } from "#lib/components/ui/label/index.ts";
	import * as NativeSelect from "#lib/components/ui/native-select/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import CategoryAxisControls, {
		axisSelection,
		newAxis,
	} from "#lib/features/analytics/components/category-axis-controls.svelte";
	import CooccurrenceHeatmap from "#lib/features/analytics/components/cooccurrence-heatmap.svelte";
	import {
		fallbackSharedUnit,
		minCountSchema,
		sharedUnits,
		UNIT_OPTIONS,
		type CountsUnit,
	} from "#lib/features/analytics/schemas.ts";
	import { isNotFoundError } from "#lib/features/common/errors.ts";
	import { createQuery } from "@tanstack/svelte-query";

	type CooccurrenceQuery = AnalyticsCooccurrenceData["query"];

	let rows = $state(newAxis());
	let columns = $state(newAxis());
	let unit = $state<CountsUnit>("mention");
	let minCount = $state("1");
	let rowCursor = $state(1);
	let colCursor = $state(1);

	const allowedUnits = $derived(sharedUnits(rows.category, columns.category));
	const rowSelection = $derived(axisSelection(rows));
	const colSelection = $derived(axisSelection(columns));
	const minCountCheck = $derived(minCountSchema.safeParse(minCount));

	// The request for the current choices, or `null` while they are incomplete or invalid.
	const request = $derived.by((): CooccurrenceQuery | null => {
		if (
			rowSelection.status !== "ready" ||
			colSelection.status !== "ready" ||
			!minCountCheck.success
		) {
			return null;
		}
		return {
			row_category: rows.category,
			...(rowSelection.key ? { row_key: rowSelection.key } : {}),
			...(rowSelection.nodes ? { row_nodes: rowSelection.nodes } : {}),
			...(rowSelection.show ? { row_show: rowSelection.show } : {}),
			col_category: columns.category,
			...(colSelection.key ? { col_key: colSelection.key } : {}),
			...(colSelection.nodes ? { col_nodes: colSelection.nodes } : {}),
			...(colSelection.show ? { col_show: colSelection.show } : {}),
			unit,
			min_count: minCountCheck.data,
			row_cursor: rowCursor,
			col_cursor: colCursor,
		};
	});

	function resetCursors() {
		rowCursor = 1;
		colCursor = 1;
	}

	function onAxisChange() {
		unit = fallbackSharedUnit(rows.category, columns.category, unit);
		resetCursors();
	}

	function setUnit(value: CountsUnit) {
		unit = value;
		resetCursors();
	}

	function setMinCount(value: string) {
		minCount = value;
		resetCursors();
	}

	const cooccurrenceQuery = createQuery(() => ({
		...analyticsCooccurrenceOptions({
			client,
			query: request ?? {
				row_category: rows.category,
				col_category: columns.category,
				unit,
			},
		}),
		enabled: request !== null,
	}));
</script>

<div class="flex flex-col gap-4">
	<div class="flex flex-wrap items-start gap-8">
		<fieldset class="flex flex-col gap-4">
			<legend class="mb-2 font-medium">Rows</legend>
			<CategoryAxisControls
				bind:axis={rows}
				idPrefix="cooccurrence-rows"
				labelPrefix="Rows"
				onchange={onAxisChange}
			/>
		</fieldset>
		<fieldset class="flex flex-col gap-4">
			<legend class="mb-2 font-medium">Columns</legend>
			<CategoryAxisControls
				bind:axis={columns}
				idPrefix="cooccurrence-columns"
				labelPrefix="Columns"
				onchange={onAxisChange}
			/>
		</fieldset>
	</div>

	<div class="flex flex-wrap items-start gap-4">
		<div class="flex flex-col gap-1">
			<Label for="cooccurrence-unit">Unit</Label>
			<NativeSelect.Root
				id="cooccurrence-unit"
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
		<div class="flex flex-col gap-1">
			<Label for="cooccurrence-min-count">Minimum count</Label>
			<Input
				id="cooccurrence-min-count"
				inputmode="numeric"
				aria-invalid={minCountCheck.success ? undefined : true}
				aria-describedby={minCountCheck.success
					? undefined
					: "cooccurrence-min-count-error"}
				bind:value={() => minCount, setMinCount}
			/>
			{#if !minCountCheck.success}
				<p
					id="cooccurrence-min-count-error"
					role="alert"
					class="text-sm text-destructive"
				>
					{minCountCheck.error.issues[0]?.message}
				</p>
			{/if}
		</div>
	</div>

	{#if request === null}
		<p class="text-sm text-muted-foreground">
			Choose a key, enter node paths and fix any invalid input to see
			co-occurrence.
		</p>
	{:else if cooccurrenceQuery.isPending}
		<Spinner />
	{:else if cooccurrenceQuery.isError}
		<p
			role="alert"
			class="text-sm text-destructive"
		>
			{isNotFoundError(cooccurrenceQuery.error)
				? "No ontology node or metadata key has that name."
				: "Failed to load annotation co-occurrence."}
		</p>
	{:else if cooccurrenceQuery.data.rows.items.length === 0 || cooccurrenceQuery.data.columns.items.length === 0}
		<p class="text-sm text-muted-foreground">No results.</p>
	{:else}
		{@const data = cooccurrenceQuery.data}
		<CooccurrenceHeatmap
			rows={data.rows.items}
			columns={data.columns.items}
			cells={data.cells}
		/>
		<div class="flex flex-wrap items-center gap-8">
			<div class="flex items-center gap-4">
				<Button
					variant="outline"
					aria-label="Previous rows"
					disabled={data.rows.previous_cursor == null}
					onclick={() => (rowCursor = data.rows.previous_cursor ?? 1)}
					>Previous</Button
				>
				<span class="text-sm">
					Rows {request.row_cursor} of {data.rows.total_pages}
				</span>
				<Button
					variant="outline"
					aria-label="Next rows"
					disabled={data.rows.next_cursor == null}
					onclick={() =>
						(rowCursor = data.rows.next_cursor ?? rowCursor)}
					>Next</Button
				>
			</div>
			<div class="flex items-center gap-4">
				<Button
					variant="outline"
					aria-label="Previous columns"
					disabled={data.columns.previous_cursor == null}
					onclick={() =>
						(colCursor = data.columns.previous_cursor ?? 1)}
					>Previous</Button
				>
				<span class="text-sm">
					Columns {request.col_cursor} of {data.columns.total_pages}
				</span>
				<Button
					variant="outline"
					aria-label="Next columns"
					disabled={data.columns.next_cursor == null}
					onclick={() =>
						(colCursor = data.columns.next_cursor ?? colCursor)}
					>Next</Button
				>
			</div>
		</div>
	{/if}
</div>
