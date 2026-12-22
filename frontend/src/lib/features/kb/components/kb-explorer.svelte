<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		kbListEntitiesOptions,
		ontologyGetOptions,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import type { KbEntityOrderBy } from "#lib/clients/core/types.gen.ts";
	import OffsetPagination from "#lib/components/offset-pagination.svelte";
	import * as Alert from "#lib/components/ui/alert/index.ts";
	import { Badge } from "#lib/components/ui/badge/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Input } from "#lib/components/ui/input/index.ts";
	import { Skeleton } from "#lib/components/ui/skeleton/index.ts";
	import * as Table from "#lib/components/ui/table/index.ts";
	import { PAGE_SIZE } from "#lib/features/common/constants.ts";
	import { sanitizeOffsetParam } from "#lib/features/common/sanitizers.ts";
	import KbRebuildButton from "#lib/features/kb/components/kb-rebuild-button.svelte";
	import KbTypeSelector from "#lib/features/kb/components/kb-type-selector.svelte";
	import { kbOffsetToPage } from "#lib/features/kb/schemas.ts";
	import {
		getOntologyBadgeClass,
		isValidKbOrderBy,
	} from "#lib/features/kb/types.ts";
	import { cn } from "#lib/utils.ts";
	import { goto } from "$app/navigation";
	import { resolve } from "$app/paths";
	import ArrowDownIcon from "@lucide/svelte/icons/arrow-down";
	import ArrowUpIcon from "@lucide/svelte/icons/arrow-up";
	import SearchIcon from "@lucide/svelte/icons/search";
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
			search: ssp.string(""),
			order_by: {
				encode: (value: KbEntityOrderBy) => value,
				decode: (value: string | null) =>
					isValidKbOrderBy(value) ? value : "mention_count",
				defaultValue: "mention_count" as KbEntityOrderBy,
			},
			nodes: ssp.array<string>([]),
		},
		{ showDefaults: false },
	);

	const trimmedSearch = $derived(params.search.trim());

	const ontologyQuery = createQuery(() => ontologyGetOptions({ client }));

	const validNodes = $derived(
		ontologyQuery.data != null
			? params.nodes.filter(
					(node) => node in (ontologyQuery.data?.nodes ?? {}),
				)
			: params.nodes,
	);

	const entitiesQuery = createQuery(() =>
		kbListEntitiesOptions({
			client,
			query: {
				cursor: kbOffsetToPage(params.offset, PAGE_SIZE),
				limit: PAGE_SIZE,
				order_by: params.order_by,
				search: trimmedSearch.length > 0 ? trimmedSearch : undefined,
				nodes: validNodes.length > 0 ? validNodes : undefined,
			},
		}),
	);

	function handleSort(orderBy: KbEntityOrderBy) {
		params.order_by = orderBy;
		params.offset = 0;
	}

	function handleSearchInput(event: Event) {
		const target = event.currentTarget as HTMLInputElement;
		params.search = target.value;
		params.offset = 0;
	}

	function handleRowClick(kbId: number) {
		void goto(resolve("/(main)/kb/[id]", { id: String(kbId) }));
	}

	function getAriaSort(
		column: KbEntityOrderBy,
	): "ascending" | "descending" | undefined {
		if (params.order_by !== column) {
			return undefined;
		}
		return column === "canonical_name" ? "ascending" : "descending";
	}
</script>

{#snippet sortHeader({
	label,
	value,
}: {
	label: string;
	value: KbEntityOrderBy;
})}
	<Button
		variant="ghost"
		size="sm"
		type="button"
		class="-ml-2 h-8 font-medium"
		onclick={() => handleSort(value)}
	>
		{label}
		{#if params.order_by === value}
			{#if value === "canonical_name"}
				<ArrowUpIcon
					data-icon="inline-end"
					aria-hidden="true"
				/>
			{:else}
				<ArrowDownIcon
					data-icon="inline-end"
					aria-hidden="true"
				/>
			{/if}
		{/if}
	</Button>
{/snippet}

<div class="flex min-h-0 flex-1 flex-col gap-4">
	<div class="flex flex-wrap items-center justify-between gap-3">
		<div class="flex flex-wrap items-center gap-3">
			<div class="relative w-72">
				<SearchIcon
					class="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground"
					aria-hidden="true"
				/>
				<Input
					type="search"
					aria-label="Search Knowledge Base entities"
					placeholder="Search entities or aliases..."
					value={params.search}
					oninput={handleSearchInput}
					class="pl-8"
				/>
			</div>
			<KbTypeSelector
				nodes={validNodes}
				onSelect={(selectedNodes) => {
					params.nodes = selectedNodes;
					params.offset = 0;
				}}
			/>
		</div>
		<KbRebuildButton />
	</div>

	<div
		class="flex min-h-0 flex-1 flex-col overflow-clip rounded-lg border bg-card"
	>
		{#if entitiesQuery.isPending}
			<div class="flex flex-1 flex-col gap-1 p-2">
				<Skeleton class="h-10 w-full" />
				{#each Array(PAGE_SIZE) as _, index (index)}
					<Skeleton class="h-8 w-full" />
				{/each}
			</div>
		{:else if entitiesQuery.isError}
			<div class="flex flex-1 items-center justify-center p-4">
				<Alert.Root
					variant="destructive"
					class="max-w-lg"
				>
					<Alert.Title>Failed to load Knowledge Base</Alert.Title>
					<Alert.Description>
						Could not load Knowledge Base entities. Please try
						again.
					</Alert.Description>
				</Alert.Root>
			</div>
		{:else if entitiesQuery.data}
			{@const items = entitiesQuery.data.items}
			{@const total = entitiesQuery.data.total ?? 0}

			{#if total === 0 || items.length === 0}
				<div
					class="flex flex-1 flex-col items-center justify-center gap-2 p-8 text-center"
				>
					<p class="text-sm font-medium text-foreground">
						No Knowledge Base entities found
					</p>
					<p class="text-sm text-muted-foreground">
						Try adjusting your search or ontology type filters.
					</p>
				</div>
			{:else}
				<div class="min-h-0 flex-1 overflow-auto">
					<Table.Root>
						<Table.Header class="sticky top-0 bg-muted">
							<Table.Row>
								<Table.Head
									scope="col"
									aria-sort={getAriaSort("canonical_name")}
								>
									{@render sortHeader({
										label: "Canonical Name",
										value: "canonical_name",
									})}
								</Table.Head>
								<Table.Head scope="col">Type</Table.Head>
								<Table.Head scope="col">Aliases</Table.Head>
								<Table.Head
									scope="col"
									class="text-right"
									aria-sort={getAriaSort("mention_count")}
								>
									{@render sortHeader({
										label: "Mention Count",
										value: "mention_count",
									})}
								</Table.Head>
								<Table.Head
									scope="col"
									class="text-right"
									aria-sort={getAriaSort("document_count")}
								>
									{@render sortHeader({
										label: "Document Count",
										value: "document_count",
									})}
								</Table.Head>
							</Table.Row>
						</Table.Header>
						<Table.Body>
							{#each items as entity (entity.id)}
								<Table.Row
									class="cursor-pointer even:bg-alternate-row hover:bg-muted/60"
									onclick={() => handleRowClick(entity.id)}
								>
									<Table.Cell class="font-medium">
										<a
											href={resolve("/(main)/kb/[id]", {
												id: String(entity.id),
											})}
											class="hover:underline"
											onclick={(e) => e.stopPropagation()}
										>
											{entity.canonical_name}
										</a>
									</Table.Cell>
									<Table.Cell>
										<Badge
											variant="outline"
											class={cn(
												"text-black",
												getOntologyBadgeClass(
													entity.color,
												),
											)}
										>
											{entity.ontology_name}
										</Badge>
									</Table.Cell>
									<Table.Cell
										class="max-w-md truncate text-muted-foreground"
									>
										{entity.aliases?.join(", ") || "—"}
									</Table.Cell>
									<Table.Cell class="text-right tabular-nums">
										{entity.mention_count.toLocaleString()}
									</Table.Cell>
									<Table.Cell class="text-right tabular-nums">
										{entity.document_count.toLocaleString()}
									</Table.Cell>
								</Table.Row>
							{/each}
						</Table.Body>
					</Table.Root>
				</div>
				<div
					class="flex items-center justify-between gap-4 border-t bg-muted p-2"
				>
					<span
						class="text-sm whitespace-nowrap text-muted-foreground"
					>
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
</div>
