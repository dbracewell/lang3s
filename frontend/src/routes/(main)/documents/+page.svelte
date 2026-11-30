<script lang="ts">
	import { client } from "#lib/api.ts";
	import { documentsGetAllInfiniteOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import InfiniteScroll from "#lib/components/infinite-scroll.svelte";
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import { resolve } from "$app/paths";
	import { createInfiniteQuery } from "@tanstack/svelte-query";

	const documents = createInfiniteQuery(() => ({
		...documentsGetAllInfiniteOptions({
			client,
		}),
		getNextPageParam: (lastPage) => lastPage.next_cursor,
		initialPageParam: 1,
	}));
	const totalDocuments = $derived(documents.data?.pages[0]?.total ?? 0);
</script>

<ScrollableBox.Container class="m-1 gap-2">
	<ScrollableBox.Header>
		<h1>
			{totalDocuments.toLocaleString()} Total Documents
		</h1>
		<h3 class="pageSubheading">
			Click on a document to view its details and associated annotations
		</h3>
	</ScrollableBox.Header>
	<ScrollableBox.ScrollArea
		outerClass="border-0!"
		class="space-y-6"
	>
		{#each documents.data?.pages ?? [] as documentPage, i (documents.data?.pageParams[i] ?? i)}
			{#each documentPage.items as document (document.id)}
				<div>
					<a
						href={resolve(`/(main)/documents/[id]`, {
							id: document.id,
						})}
						class="link w-full"
					>
						<div class="font-bold">{document.title}</div>
					</a>
					<div class="text-sm text-muted-foreground">
						{document.snippet}
					</div>
				</div>
			{/each}
		{/each}
		<InfiniteScroll
			hasNextPage={documents.hasNextPage}
			isFetchingNextPage={documents.isFetchingNextPage}
			fetchNextPage={() => documents.fetchNextPage()}
		/>
	</ScrollableBox.ScrollArea>
</ScrollableBox.Container>
