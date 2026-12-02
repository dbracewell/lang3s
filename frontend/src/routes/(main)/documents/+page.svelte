<script lang="ts">
	import { client } from "#lib/api.ts";
	import { documentsGetAllInfiniteOptions } from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import InfiniteScroll from "#lib/components/infinite-scroll.svelte";
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import { DocumentList } from "#lib/features/documents/index.ts";
	import { createInfiniteQuery } from "@tanstack/svelte-query";

	const documents = createInfiniteQuery(() => ({
		...documentsGetAllInfiniteOptions({
			client,
		}),
		getNextPageParam: (lastPage) => lastPage.next_cursor,
		initialPageParam: 1,
	}));
	const totalDocuments = $derived(documents.data?.pages[0]?.total ?? 0);
	const documentItems = $derived(
		documents.data?.pages.flatMap((documentPage) => documentPage.items) ??
			[],
	);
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
		<DocumentList
			documents={documentItems}
			total={totalDocuments}
		/>
		<InfiniteScroll
			hasNextPage={documents.hasNextPage}
			isFetchingNextPage={documents.isFetchingNextPage}
			fetchNextPage={() => documents.fetchNextPage()}
		/>
	</ScrollableBox.ScrollArea>
</ScrollableBox.Container>
