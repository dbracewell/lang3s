<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		analyticsCountsOptions,
		metadataGetBySourceOptions,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type { AnalyticsCountsData } from "#lib/clients/core/types.gen.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import { Label } from "#lib/components/ui/label/index.ts";
	import * as NativeSelect from "#lib/components/ui/native-select/index.ts";
	import * as RadioGroup from "#lib/components/ui/radio-group/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import * as Table from "#lib/components/ui/table/index.ts";
	import {
		CATEGORY_UNITS,
		COUNTS_CATEGORIES,
		fallbackUnit,
		MAX_NODES,
		metadataKeyNames,
		metadataSourceFor,
		nodePathSchema,
		UNIT_OPTIONS,
		type CountsCategory,
		type CountsUnit,
	} from "#lib/features/analytics/schemas.ts";
	import { isNotFoundError } from "#lib/features/common/errors.ts";
	import { createQuery } from "@tanstack/svelte-query";

	type CountsQuery = AnalyticsCountsData["query"];
	type NodeMode = "all" | "specific";
	type NodePathField = { id: number; value: string };

	let category = $state<CountsCategory>("node");
	let unit = $state<CountsUnit>("mention");
	let key = $state("");
	let nodeMode = $state<NodeMode>("all");
	let nextPathId = 1;
	let paths = $state<NodePathField[]>([{ id: 0, value: "" }]);
	let cursor = $state(1);

	const isMetadata = $derived(metadataSourceFor(category) !== undefined);
	const allowedUnits = $derived(CATEGORY_UNITS[category]);

	// Blank paths are ignored; any other path must match the API's rule.
	const pathChecks = $derived(
		paths.map((path) =>
			path.value.trim() === ""
				? undefined
				: nodePathSchema.safeParse(path.value),
		),
	);
	const anyInvalidPath = $derived(
		pathChecks.some((check) => check !== undefined && !check.success),
	);
	const validNodes = $derived(
		pathChecks.flatMap((check) => (check?.success ? [check.data] : [])),
	);

	// The request for the current choices, or `null` while they are incomplete or invalid.
	const request = $derived.by((): CountsQuery | null => {
		if (isMetadata) {
			return key ? { category, unit, key, cursor } : null;
		}
		if (nodeMode === "all") {
			return { category, unit, cursor };
		}
		return anyInvalidPath || validNodes.length === 0
			? null
			: { category, unit, nodes: validNodes, cursor };
	});

	function setCategory(value: CountsCategory) {
		category = value;
		unit = fallbackUnit(value, unit);
		key = "";
		cursor = 1;
	}

	function setUnit(value: CountsUnit) {
		unit = value;
		cursor = 1;
	}

	function setKey(value: string) {
		key = value;
		cursor = 1;
	}

	function setNodeMode(value: string) {
		nodeMode = value as NodeMode;
		cursor = 1;
	}

	function setPath(index: number, value: string) {
		paths[index]!.value = value;
		cursor = 1;
	}

	function addPath() {
		paths.push({ id: nextPathId++, value: "" });
	}

	function removePath(index: number) {
		paths.splice(index, 1);
		cursor = 1;
	}

	const metadataQuery = createQuery(() => ({
		...metadataGetBySourceOptions({ client }),
		enabled: isMetadata,
	}));
	const keyNames = $derived(metadataKeyNames(metadataQuery.data, category));

	const countsQuery = createQuery(() => ({
		...analyticsCountsOptions({
			client,
			query: request ?? { category, unit },
		}),
		enabled: request !== null,
	}));
</script>

<div class="flex flex-col gap-4">
	<div class="flex flex-wrap items-start gap-4">
		<div class="flex flex-col gap-1">
			<Label for="counts-category">Category</Label>
			<NativeSelect.Root
				id="counts-category"
				bind:value={() => category, setCategory}
			>
				{#each COUNTS_CATEGORIES as option (option.value)}
					<NativeSelect.Option value={option.value}
						>{option.label}</NativeSelect.Option
					>
				{/each}
			</NativeSelect.Root>
		</div>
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
		{#if isMetadata}
			<div class="flex flex-col gap-1">
				<Label for="counts-key">Key</Label>
				<NativeSelect.Root
					id="counts-key"
					bind:value={() => key, setKey}
				>
					<NativeSelect.Option value=""
						>Choose a key</NativeSelect.Option
					>
					{#each keyNames as name (name)}
						<NativeSelect.Option value={name}
							>{name}</NativeSelect.Option
						>
					{/each}
				</NativeSelect.Root>
				{#if metadataQuery.isError}
					<p
						role="alert"
						class="text-sm text-destructive"
					>
						Failed to load metadata keys.
					</p>
				{/if}
			</div>
		{/if}
	</div>

	{#if !isMetadata}
		<fieldset class="flex flex-col gap-2">
			<legend class="mb-2 text-sm font-medium">Nodes</legend>
			<RadioGroup.Root
				class="flex flex-wrap gap-4"
				bind:value={() => nodeMode, setNodeMode}
			>
				<div class="flex items-center gap-2">
					<RadioGroup.Item
						id="counts-nodes-all"
						value="all"
					/>
					<Label for="counts-nodes-all">All nodes</Label>
				</div>
				<div class="flex items-center gap-2">
					<RadioGroup.Item
						id="counts-nodes-specific"
						value="specific"
					/>
					<Label for="counts-nodes-specific">Specific nodes</Label>
				</div>
			</RadioGroup.Root>
			{#if nodeMode === "specific"}
				{#each paths as path, index (path.id)}
					{@const check = pathChecks[index]}
					{@const invalid = check !== undefined && !check.success}
					{@const inputId = `counts-node-path-${path.id}`}
					{@const errorId = `${inputId}-error`}
					<div class="flex flex-col gap-1">
						<Label for={inputId}>Node path {index + 1}</Label>
						<div class="flex items-center gap-2">
							<Input
								id={inputId}
								aria-invalid={invalid ? true : undefined}
								aria-describedby={invalid ? errorId : undefined}
								bind:value={
									() => path.value,
									(value) => setPath(index, value)
								}
							/>
							<Button
								variant="outline"
								aria-label={`Remove path ${index + 1}`}
								disabled={paths.length === 1}
								onclick={() => removePath(index)}>Remove</Button
							>
						</div>
						{#if invalid}
							<p
								id={errorId}
								role="alert"
								class="text-sm text-destructive"
							>
								{check.error.issues[0]?.message}
							</p>
						{/if}
					</div>
				{/each}
				<div>
					<Button
						variant="outline"
						disabled={paths.length >= MAX_NODES}
						onclick={addPath}>Add path</Button
					>
				</div>
			{/if}
		</fieldset>
	{/if}

	{#if request === null}
		<p class="text-sm text-muted-foreground">
			{#if isMetadata}
				Choose a key to see counts.
			{:else if anyInvalidPath}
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
							>{row.item === row.label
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
