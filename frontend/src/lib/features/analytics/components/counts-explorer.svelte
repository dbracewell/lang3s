<script lang="ts">
	import { createQuery } from "@tanstack/svelte-query";
	import { client } from "#lib/api.ts";
	import {
		analyticsQueryOptions,
		metadataGetBySourceOptions,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type {
		AnalyticsDisplay,
		AnalyticsValue,
		MetadataAggregation,
		QueryCategory,
	} from "#lib/clients/core/types.gen.ts";
	import * as Alert from "#lib/components/ui/alert/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Checkbox } from "#lib/components/ui/checkbox/index.ts";
	import { Label } from "#lib/components/ui/label/index.ts";
	import * as NativeSelect from "#lib/components/ui/native-select/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import * as Table from "#lib/components/ui/table/index.ts";
	import { isNotFoundError } from "#lib/features/common/errors.ts";
	import {
		AGGREGATION_OPTIONS,
		ANALYTICS_CATEGORIES,
		CATEGORY_DISPLAYS,
		CATEGORY_VALUES,
		DEFAULT_DISPLAYS,
		DEFAULT_VALUES,
		fallbackDisplay,
		fallbackValue,
		isMetadataCategory,
		metadataKeyNames,
	} from "../schemas.ts";

	const PAGE_SIZE = 25;

	let category = $state<QueryCategory>("annotation");
	let display = $state<AnalyticsDisplay>(DEFAULT_DISPLAYS.annotation);
	let value = $state<AnalyticsValue>(DEFAULT_VALUES.annotation);
	let aggregation = $state<MetadataAggregation>("mean");
	let selectedKeys: string[] = $state([]);
	let cursor = $state(1);

	const showDisplay = $derived(category !== "topic");
	const showAggregation = $derived(value === "metadata_value");
	const showKeys = $derived(isMetadataCategory(category));

	const displayOptions = $derived(CATEGORY_DISPLAYS[category]);
	const valueOptions = $derived(CATEGORY_VALUES[category]);

	const metadataQuery = createQuery(() => ({
		...metadataGetBySourceOptions({ client }),
		enabled: showKeys,
	}));

	const availableKeys = $derived(
		metadataKeyNames(metadataQuery.data, category, value),
	);

	const activeKeys = $derived(
		selectedKeys.filter((key) => availableKeys.includes(key)),
	);

	const analyticsQuery = createQuery(() =>
		analyticsQueryOptions({
			client,
			query: {
				category,
				display: showDisplay ? display : undefined,
				value,
				aggregation: showAggregation ? aggregation : undefined,
				keys:
					showKeys && activeKeys.length > 0 ? activeKeys : undefined,
				cursor,
				limit: PAGE_SIZE,
			},
		}),
	);

	function handleCategoryChange(next: QueryCategory) {
		category = next;
		display = fallbackDisplay(next, display);
		value = fallbackValue(next, value);
		selectedKeys = [];
		cursor = 1;
	}

	function handleDisplayChange(next: AnalyticsDisplay) {
		display = next;
		cursor = 1;
	}

	function handleValueChange(next: AnalyticsValue) {
		value = next;
		const eligible = metadataKeyNames(metadataQuery.data, category, next);
		selectedKeys = selectedKeys.filter((key) => eligible.includes(key));
		cursor = 1;
	}

	function handleAggregationChange(next: MetadataAggregation) {
		aggregation = next;
		cursor = 1;
	}

	function toggleKey(key: string, checked: boolean) {
		selectedKeys = checked
			? [...activeKeys, key]
			: activeKeys.filter((item) => item !== key);
		cursor = 1;
	}

	function clearKeys() {
		selectedKeys = [];
		cursor = 1;
	}

	function formatValue(num: number): string {
		return Number.isInteger(num)
			? String(num)
			: Number(num.toFixed(4)).toString();
	}
</script>

<div class="flex flex-col gap-4">
	<div class="flex flex-wrap items-end gap-4">
		<div class="flex flex-col gap-1">
			<Label for="analytics-category">Category</Label>
			<NativeSelect.Root
				id="analytics-category"
				bind:value={() => category, handleCategoryChange}
			>
				{#each ANALYTICS_CATEGORIES as option (option.value)}
					<NativeSelect.Option value={option.value}>
						{option.label}
					</NativeSelect.Option>
				{/each}
			</NativeSelect.Root>
		</div>

		{#if showDisplay}
			<div class="flex flex-col gap-1">
				<Label for="analytics-display">Display</Label>
				<NativeSelect.Root
					id="analytics-display"
					bind:value={() => display, handleDisplayChange}
				>
					{#each displayOptions as option (option.value)}
						<NativeSelect.Option value={option.value}>
							{option.label}
						</NativeSelect.Option>
					{/each}
				</NativeSelect.Root>
			</div>
		{/if}

		<div class="flex flex-col gap-1">
			<Label for="analytics-value">Value</Label>
			<NativeSelect.Root
				id="analytics-value"
				bind:value={() => value, handleValueChange}
			>
				{#each valueOptions as option (option.value)}
					<NativeSelect.Option value={option.value}>
						{option.label}
					</NativeSelect.Option>
				{/each}
			</NativeSelect.Root>
		</div>

		{#if showAggregation}
			<div class="flex flex-col gap-1">
				<Label for="analytics-aggregation">Aggregation</Label>
				<NativeSelect.Root
					id="analytics-aggregation"
					bind:value={() => aggregation, handleAggregationChange}
				>
					{#each AGGREGATION_OPTIONS as option (option.value)}
						<NativeSelect.Option value={option.value}>
							{option.label}
						</NativeSelect.Option>
					{/each}
				</NativeSelect.Root>
			</div>
		{/if}
	</div>

	{#if showKeys}
		<fieldset class="flex flex-col gap-2 rounded-md border p-3">
			<div class="flex items-center justify-between gap-2">
				<legend class="px-1 text-sm font-medium">Metadata keys</legend>
				{#if activeKeys.length > 0}
					<Button
						variant="ghost"
						size="sm"
						type="button"
						onclick={clearKeys}
					>
						All keys
					</Button>
				{/if}
			</div>

			{#if metadataQuery.isPending}
				<div
					class="flex items-center gap-2 text-sm text-muted-foreground"
				>
					<Spinner />
					<span>Loading metadata keys...</span>
				</div>
			{:else if metadataQuery.isError}
				<Alert.Root variant="destructive">
					<Alert.Description>
						Failed to load metadata keys.
					</Alert.Description>
				</Alert.Root>
			{:else if availableKeys.length === 0}
				<p class="text-sm text-muted-foreground">
					{showAggregation
						? "No numeric or boolean metadata keys registered."
						: "No metadata keys registered."}
				</p>
			{:else}
				<p class="text-xs text-muted-foreground">
					All keys are included unless specific keys are selected.
				</p>
				<div class="flex flex-wrap gap-3">
					{#each availableKeys as keyName (keyName)}
						{@const keyId = `analytics-key-${keyName}`}
						<div class="flex items-center gap-2">
							<Checkbox
								id={keyId}
								checked={activeKeys.includes(keyName)}
								onCheckedChange={(checked) =>
									toggleKey(keyName, !!checked)}
							/>
							<Label for={keyId}>{keyName}</Label>
						</div>
					{/each}
				</div>
			{/if}
		</fieldset>
	{/if}

	{#if analyticsQuery.isPending}
		<div class="flex items-center gap-2 py-8 text-muted-foreground">
			<Spinner />
			<span>Loading analytics...</span>
		</div>
	{:else if analyticsQuery.isError}
		<Alert.Root variant="destructive">
			<Alert.Title>Failed to load analytics</Alert.Title>
			<Alert.Description>
				{isNotFoundError(analyticsQuery.error)
					? "No ontology node or metadata key has that name."
					: "Failed to load analytics."}
			</Alert.Description>
		</Alert.Root>
	{:else if analyticsQuery.data}
		{@const items = analyticsQuery.data.items}
		{@const total = analyticsQuery.data.total ?? 0}
		{@const totalPages = analyticsQuery.data.total_pages ?? 0}
		{@const previousCursor = analyticsQuery.data.previous_cursor ?? null}
		{@const nextCursor = analyticsQuery.data.next_cursor ?? null}

		{#if items.length === 0}
			<p class="py-8 text-sm text-muted-foreground">
				No analytics results matched your query.
			</p>
		{:else}
			<section
				aria-label="Analytics results"
				class="overflow-x-auto"
			>
				<Table.Root>
					<Table.Header>
						<Table.Row>
							<Table.Head>Display</Table.Head>
							<Table.Head>Value</Table.Head>
						</Table.Row>
					</Table.Header>
					<Table.Body>
						{#each items as item, index (`${item.display}-${index}`)}
							<Table.Row>
								<Table.Cell>{item.display}</Table.Cell>
								<Table.Cell
									>{formatValue(item.value)}</Table.Cell
								>
							</Table.Row>
						{/each}
					</Table.Body>
				</Table.Root>
			</section>

			<div class="flex items-center justify-between gap-4">
				<span class="text-sm text-muted-foreground">
					Page {cursor} of {totalPages} ({total} total)
				</span>
				<div class="flex items-center gap-2">
					<Button
						variant="outline"
						size="sm"
						type="button"
						disabled={previousCursor == null}
						onclick={() => {
							if (previousCursor != null) {
								cursor = previousCursor;
							}
						}}
					>
						Previous
					</Button>
					<Button
						variant="outline"
						size="sm"
						type="button"
						disabled={nextCursor == null}
						onclick={() => {
							if (nextCursor != null) {
								cursor = nextCursor;
							}
						}}
					>
						Next
					</Button>
				</div>
			</div>
		{/if}
	{/if}
</div>
