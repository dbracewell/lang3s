<script lang="ts">
	import { client } from "#lib/api.ts";
	import { analyticsAnnotationCountsOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type { AnalyticsAnnotationCountsData } from "#lib/clients/core/types.gen.ts";
	import { Checkbox } from "#lib/components/ui/checkbox/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import { Label } from "#lib/components/ui/label/index.ts";
	import { Spinner } from "#lib/components/ui/spinner/index.ts";
	import * as Table from "#lib/components/ui/table/index.ts";
	import {
		annotationCountsFiltersSchema,
		GROUP_BY_OPTIONS,
		MAX_GROUP_BY,
		orderGroupBy,
		type AnnotationCountsFiltersInput,
		type GroupBy,
	} from "#lib/features/analytics/schemas.ts";
	import { isNotFoundError } from "#lib/features/common/errors.ts";
	import { createQuery } from "@tanstack/svelte-query";
	import { z } from "zod";

	type CountsQuery = AnalyticsAnnotationCountsData["query"];

	let selected = $state<GroupBy[]>(["type"]);
	let filters = $state<AnnotationCountsFiltersInput>({
		type: "",
		limit: "100",
		node: "",
		depth: "",
	});

	const nodeSelected = $derived(selected.includes("node"));
	// Depth only applies while node is selected, so a stale depth never blocks other requests.
	const parsed = $derived(
		annotationCountsFiltersSchema.safeParse({
			...filters,
			depth: nodeSelected ? filters.depth : "",
		}),
	);
	const fieldErrors = $derived(
		parsed.success ? {} : z.flattenError(parsed.error).fieldErrors,
	);

	// The parameters of the last valid input; invalid input keeps the previous request.
	let applied = $state<CountsQuery>({ group_by: ["type"], limit: 100 });

	function apply() {
		if (parsed.success) {
			const { depth, ...rest } = parsed.data;
			applied = {
				...rest,
				node_depth: depth,
				group_by: orderGroupBy(selected),
			};
		}
	}

	function setSelected(option: GroupBy, checked: boolean) {
		selected = checked
			? [...selected, option]
			: selected.filter((s) => s !== option);
		apply();
	}

	function setFilter(
		field: keyof AnnotationCountsFiltersInput,
		value: string,
	) {
		filters[field] = value;
		apply();
	}

	const countsQuery = createQuery(() =>
		analyticsAnnotationCountsOptions({ client, query: applied }),
	);
</script>

{#snippet fieldError(id: string, messages: string[] | undefined)}
	{#if messages}
		<p
			{id}
			role="alert"
			class="text-sm text-destructive"
		>
			{messages[0]}
		</p>
	{/if}
{/snippet}

<div class="flex flex-col gap-4">
	<fieldset class="flex flex-wrap items-center gap-4">
		<legend class="mb-2 text-sm font-medium">Group by</legend>
		{#each GROUP_BY_OPTIONS as option (option)}
			{@const checked = selected.includes(option)}
			<div class="flex items-center gap-2">
				<Checkbox
					id={`group-by-${option}`}
					bind:checked={
						() => checked, (value) => setSelected(option, value)
					}
					disabled={checked
						? selected.length === 1
						: selected.length === MAX_GROUP_BY}
				/>
				<Label for={`group-by-${option}`}>{option}</Label>
			</div>
		{/each}
	</fieldset>

	<div class="flex flex-wrap items-start gap-4">
		<div class="flex flex-col gap-1">
			<Label for="counts-type">Type</Label>
			<Input
				id="counts-type"
				bind:value={
					() => filters.type, (value) => setFilter("type", value)
				}
			/>
		</div>
		<div class="flex flex-col gap-1">
			<Label for="counts-limit">Limit</Label>
			<Input
				id="counts-limit"
				inputmode="numeric"
				aria-invalid={fieldErrors.limit ? true : undefined}
				aria-describedby={fieldErrors.limit
					? "counts-limit-error"
					: undefined}
				bind:value={
					() => filters.limit, (value) => setFilter("limit", value)
				}
			/>
			{@render fieldError("counts-limit-error", fieldErrors.limit)}
		</div>
		<div class="flex flex-col gap-1">
			<Label for="counts-node">Node</Label>
			<Input
				id="counts-node"
				aria-invalid={fieldErrors.node ? true : undefined}
				aria-describedby={fieldErrors.node
					? "counts-node-error"
					: undefined}
				bind:value={
					() => filters.node, (value) => setFilter("node", value)
				}
			/>
			{@render fieldError("counts-node-error", fieldErrors.node)}
		</div>
		<div class="flex flex-col gap-1">
			<Label for="counts-depth">Depth</Label>
			<Input
				id="counts-depth"
				inputmode="numeric"
				disabled={!nodeSelected}
				aria-invalid={fieldErrors.depth ? true : undefined}
				aria-describedby={fieldErrors.depth
					? "counts-depth-error"
					: undefined}
				bind:value={
					() => filters.depth, (value) => setFilter("depth", value)
				}
			/>
			{@render fieldError("counts-depth-error", fieldErrors.depth)}
		</div>
	</div>

	{#if countsQuery.isPending}
		<Spinner />
	{:else if countsQuery.isError}
		<p
			role="alert"
			class="text-sm text-destructive"
		>
			{applied.node !== undefined && isNotFoundError(countsQuery.error)
				? "No ontology node has that path."
				: "Failed to load annotation counts."}
		</p>
	{:else if countsQuery.data.rows.length === 0}
		<p class="text-sm text-muted-foreground">
			No annotations have been published yet.
		</p>
	{:else}
		<Table.Root>
			<Table.Header>
				<Table.Row>
					{#each applied.group_by as column (column)}
						<Table.Head scope="col">{column}</Table.Head>
					{/each}
					<Table.Head scope="col">count</Table.Head>
				</Table.Row>
			</Table.Header>
			<Table.Body>
				{#each countsQuery.data.rows as row, index (index)}
					<Table.Row>
						{#each applied.group_by as column (column)}
							<Table.Cell>{row[column] ?? "(none)"}</Table.Cell>
						{/each}
						<Table.Cell>{row.count}</Table.Cell>
					</Table.Row>
				{/each}
			</Table.Body>
		</Table.Root>
	{/if}
</div>
