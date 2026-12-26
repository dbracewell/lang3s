<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		documentsGetAllInfiniteOptions,
		kbGetEntityOptions,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import InfiniteScroll from "#lib/components/infinite-scroll.svelte";
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import * as Alert from "#lib/components/ui/alert/index.ts";
	import { Badge } from "#lib/components/ui/badge/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import * as Empty from "#lib/components/ui/empty/index.ts";
	import { Skeleton } from "#lib/components/ui/skeleton/index.ts";
	import {
		documentFilterQuery,
		parseDocumentFilters,
		type DocumentFilters,
	} from "#lib/features/common/document-filters.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import DocumentList from "#lib/features/documents/components/document-list.svelte";
	import { browser } from "$app/env";
	import { goto } from "$app/navigation";
	import { resolve } from "$app/paths";
	import { page } from "$app/state";
	import CircleAlertIcon from "@lucide/svelte/icons/circle-alert";
	import XIcon from "@lucide/svelte/icons/x";
	import { createInfiniteQuery, createQuery } from "@tanstack/svelte-query";

	const filters = $derived(parseDocumentFilters(page.url.searchParams));
	const filterQuery = $derived(documentFilterQuery(filters));
	const filtered = $derived(filterQuery !== "");

	const documents = createInfiniteQuery(() => ({
		...documentsGetAllInfiniteOptions({
			client,
			query: { topic: filters.topic, kb_id: filters.kbId },
		}),
		getNextPageParam: (lastPage) => lastPage.next_cursor,
		initialPageParam: 1,
	}));
	const totalDocuments = $derived(documents.data?.pages[0]?.total ?? 0);
	const documentItems = $derived(
		documents.data?.pages.flatMap((documentPage) => documentPage.items) ??
			[],
	);

	const entityQuery = createQuery(() => ({
		...kbGetEntityOptions({
			client,
			path: { kb_id: filters.kbId ?? 0 },
		}),
		enabled: browser && filters.kbId !== undefined,
	}));

	const heading = $derived.by(() => {
		if (!documents.data) return "Documents";
		const count = totalDocuments.toLocaleString();
		if (!filtered) return `${count} Total Documents`;
		return `${count} matching ${totalDocuments === 1 ? "document" : "documents"}`;
	});

	function showDocuments(next: DocumentFilters) {
		void goto(resolve(`/(main)/documents${documentFilterQuery(next)}`));
	}
</script>

{#snippet activeFilter(
	kind: string,
	name: string,
	clearLabel: string,
	remaining: DocumentFilters,
)}
	<div class="flex max-w-full min-w-0 items-center gap-1">
		<Badge
			variant="outline"
			class="h-auto min-w-0 shrink whitespace-normal"
		>
			<span class="shrink-0">{kind}:</span>
			<span
				class="line-clamp-2 wrap-anywhere"
				title={name}
			>
				{name}
			</span>
		</Badge>
		<Button
			type="button"
			variant="ghost"
			size="icon-xs"
			aria-label={clearLabel}
			onclick={() => showDocuments(remaining)}
		>
			<XIcon />
		</Button>
	</div>
{/snippet}

<ScrollableBox.Container class="m-1 gap-2">
	<ScrollableBox.Header>
		<h1>{heading}</h1>
		<h3 class="pageSubheading">
			Click on a document to view its details and associated annotations
		</h3>
		{#if filtered}
			<div
				role="group"
				aria-label="Active filters"
				class="flex flex-wrap gap-2 pt-1"
			>
				{#if filters.topic !== undefined}
					{@render activeFilter(
						"Topic",
						sanitizeText(filters.topic),
						"Clear topic filter",
						{ kbId: filters.kbId },
					)}
				{/if}
				{#if filters.kbId !== undefined}
					{@render activeFilter(
						"Entity",
						entityQuery.data
							? sanitizeText(entityQuery.data.canonical_name)
							: `Entity ${filters.kbId}`,
						"Clear entity filter",
						{ topic: filters.topic },
					)}
				{/if}
			</div>
		{/if}
	</ScrollableBox.Header>
	<!-- A new filter starts at the top of its list, with no documents ticked. -->
	{#key filterQuery}
		<ScrollableBox.ScrollArea
			outerClass="border-0!"
			class="space-y-6"
			aria-busy={documents.isPending}
		>
			{#if documents.data}
				{#if filtered && documentItems.length === 0}
					<Empty.Root>
						<Empty.Header>
							<Empty.Title>No matches</Empty.Title>
							<Empty.Description>
								Clear the filters to see all documents.
							</Empty.Description>
						</Empty.Header>
						<Empty.Content>
							<Button
								type="button"
								variant="outline"
								onclick={() => showDocuments({})}
							>
								Clear filters
							</Button>
						</Empty.Content>
					</Empty.Root>
				{:else}
					<DocumentList
						documents={documentItems}
						total={totalDocuments}
						{filtered}
					/>
					{#if documents.isFetchNextPageError}
						<Alert.Root variant="destructive">
							<CircleAlertIcon />
							<Alert.Description>
								Could not load more documents.
							</Alert.Description>
						</Alert.Root>
					{/if}
					<!-- Manual after an error: the sentinel is still in view and would retry forever. -->
					<InfiniteScroll
						isManual={documents.isError}
						hasNextPage={documents.hasNextPage}
						isFetchingNextPage={documents.isFetchingNextPage}
						fetchNextPage={() => documents.fetchNextPage()}
					/>
				{/if}
			{:else if documents.isError}
				<Alert.Root variant="destructive">
					<CircleAlertIcon />
					<Alert.Description>
						Could not load documents.
					</Alert.Description>
					<Alert.Action>
						<Button
							type="button"
							variant="outline"
							size="xs"
							onclick={() => documents.refetch()}
						>
							Retry
						</Button>
					</Alert.Action>
				</Alert.Root>
			{:else}
				<div
					role="status"
					class="flex flex-col gap-6"
				>
					<span class="sr-only">Loading documents</span>
					{#each { length: 5 }, index (index)}
						<Skeleton class="h-14 w-full" />
					{/each}
				</div>
			{/if}
		</ScrollableBox.ScrollArea>
	{/key}
</ScrollableBox.Container>
