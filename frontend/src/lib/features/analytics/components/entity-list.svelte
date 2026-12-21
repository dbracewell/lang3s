<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		entityCountsOptions,
		ontologyGetOptions,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";

	import type { EntityCountOrderBy } from "#lib/clients/core/index.ts";
	import HelpTooltip from "#lib/components/help-tooltip.svelte";
	import OffsetPagination from "#lib/components/offset-pagination.svelte";
	import * as Alert from "#lib/components/ui/alert/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Skeleton } from "#lib/components/ui/skeleton/index.ts";
	import * as Table from "#lib/components/ui/table/index.ts";
	import EntityTypeSelector from "#lib/features/analytics/components/entity-type-selector.svelte";
	import { MAX_ENTITY_PAGE } from "#lib/features/analytics/schemas.ts";
	import { isValidOrderBy } from "#lib/features/analytics/types.ts";
	import {
		DEFAULT_ENTITY_TYPES,
		PAGE_SIZE,
	} from "#lib/features/common/constants.ts";
	import { isNotFoundError } from "#lib/features/common/errors.ts";
	import { sanitizeOffsetParam } from "#lib/features/common/sanitizers.ts";
	import { goto } from "$app/navigation";
	import { page } from "$app/state";
	import ArrowDown from "@lucide/svelte/icons/arrow-down";
	import { createQuery } from "@tanstack/svelte-query";
	import { queryParameters, ssp } from "sveltekit-search-params";

	const params = queryParameters(
		{
			offset: {
				encode: (value: number) =>
					value === 0 ? undefined : String(value),
				decode: (value: string | null) => sanitizeOffsetParam(value),
				defaultValue: 0,
			},
			order_by: {
				encode: (value: EntityCountOrderBy) => value,
				decode: (value: string | null) => {
					if (isValidOrderBy(value)) return value;
					return "mention_count";
				},
				defaultValue: "mention_count" as EntityCountOrderBy,
			},
			nodes: ssp.array(DEFAULT_ENTITY_TYPES),
		},
		{ showDefaults: false },
	);

	// The list used to page with a `cursor` param. Drop a stale one from the URL, replacing the
	// current history entry, so page links (which copy the URL) never carry it along.
	$effect(() => {
		if (!page.url.searchParams.has("cursor")) return;
		const url = new URL(page.url.href);
		url.searchParams.delete("cursor");
		// eslint-disable-next-line svelte/no-navigation-without-resolve
		void goto(url, { replace: true, reset: false });
	});

	const entityCountsQuery = createQuery(() =>
		entityCountsOptions({
			client,
			query: {
				cursor: Math.min(
					Math.floor(params.offset / PAGE_SIZE) + 1,
					MAX_ENTITY_PAGE,
				),
				limit: PAGE_SIZE,
				order_by: params.order_by,
				nodes: params.nodes,
			},
		}),
	);

	const ontologyNodes = createQuery(() => ({
		...ontologyGetOptions({
			client: client,
		}),
	}));

	const validNodes = $derived(
		ontologyNodes.data != null
			? params.nodes.filter(
					(node) => node in (ontologyNodes.data?.nodes ?? {}),
				)
			: [],
	);

	function formatValue(num: number): string {
		return Number.isInteger(num)
			? String(num)
			: Number(num.toFixed(4)).toString();
	}
</script>

{#snippet sortButton({
	label,
	value,
}: {
	label: string;
	value: EntityCountOrderBy;
})}
	{#if value === params.order_by}
		<div class="flex items-center gap-1">
			<ArrowDown class="size-4" />
			{label}
		</div>
	{:else}
		<Button
			variant="outline"
			size="sm"
			type="button"
			onclick={() => {
				params.order_by = value;
				params.offset = 0;
			}}
		>
			{label}
		</Button>
	{/if}
{/snippet}
<div
	class="flex min-h-0 flex-1 flex-col overflow-clip rounded-lg border bg-card"
>
	{#if entityCountsQuery.isPending}
		<div class="flex flex-1 flex-col gap-1">
			<Skeleton class="h-10 w-full" />
			{#each Array(PAGE_SIZE) as _, index (index)}
				<Skeleton class="h-8 w-full" />
			{/each}
			<Skeleton class="h-10 w-full" />
		</div>
	{:else if entityCountsQuery.isError}
		<div class="flex flex-1 items-center justify-center p-4">
			<Alert.Root variant="destructive">
				<Alert.Title>Failed to load entities</Alert.Title>
				<Alert.Description>
					{isNotFoundError(entityCountsQuery.error)
						? "No ontology node key has that name."
						: "Failed to load entities."}
				</Alert.Description>
			</Alert.Root>
		</div>
	{:else if entityCountsQuery.data}
		{@const items = entityCountsQuery.data.items}
		{@const total = entityCountsQuery.data.total ?? 0}

		{#if total === 0}
			<p
				class="flex flex-1 items-center justify-center py-8 text-sm text-muted-foreground"
			>
				No analytics results matched your query.
			</p>
		{:else}
			<Table.Root>
				<Table.Header class="sticky top-0 bg-muted">
					<Table.Row>
						<Table.Head>Entity</Table.Head>
						<Table.Head
							><EntityTypeSelector
								nodes={validNodes}
								onSelect={(selectedNodes) => {
									params.nodes = selectedNodes;
									params.offset = 0;
								}}
							/></Table.Head
						>
						<Table.Head>
							<div class="flex items-center gap-1">
								{@render sortButton({
									value: "mention_count",
									label: "Mention Count",
								})}
								<HelpTooltip
									>Number of times this entity is mentioned<br
									/>(Includes multiple mentions per document.)</HelpTooltip
								>
							</div></Table.Head
						>
						<Table.Head
							><div class="flex items-center gap-1">
								{@render sortButton({
									value: "sentence_count",
									label: "Sentence Count",
								})}<HelpTooltip
									>Number of sentences in which this entity
									appears.</HelpTooltip
								>
							</div></Table.Head
						>
						<Table.Head
							><div class="flex items-center gap-1">
								{@render sortButton({
									value: "document_count",
									label: "Document Count",
								})}<HelpTooltip
									>Number of documents in which this entity
									appears.</HelpTooltip
								>
							</div></Table.Head
						>
						<Table.Head
							><div class="flex items-center gap-1">
								{@render sortButton({
									value: "mentions_per_document",
									label: "Mentions per Document",
								})}<HelpTooltip
									>Average number of times the entity is
									mentioned in documents in which it appears.</HelpTooltip
								>
							</div></Table.Head
						>
					</Table.Row>
				</Table.Header>
				<Table.Body>
					{#each items as item, index (`${item.entity_type}--${item.entity}--${index}`)}
						<Table.Row class="even:bg-alternate-row">
							<Table.Cell class="w-full">{item.entity}</Table.Cell
							>
							<Table.Cell>{item.entity_type}</Table.Cell>
							<Table.Cell class="w-10 text-center"
								>{formatValue(item.mention_count)}</Table.Cell
							>
							<Table.Cell class="w-10 text-center"
								>{formatValue(item.sentence_count)}</Table.Cell
							>
							<Table.Cell class="w-10 text-center"
								>{formatValue(item.document_count)}</Table.Cell
							>
							<Table.Cell class="w-10 text-center"
								>{formatValue(
									item.mentions_per_document,
								)}</Table.Cell
							>
						</Table.Row>
					{/each}
				</Table.Body>
			</Table.Root>
			<div
				class="flex items-center justify-between gap-4 border-t bg-muted p-2"
			>
				<span class="text-sm whitespace-nowrap text-muted-foreground">
					{total.toLocaleString()} total
				</span>
				<OffsetPagination
					{total}
					offset={params.offset}
					perPage={PAGE_SIZE}
					class="mx-0 w-auto"
				/>
			</div>
		{/if}
	{/if}
</div>
