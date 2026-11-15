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
</script>

<ScrollableBox.Container class="m-1 gap-2">
	<ScrollableBox.Header>
		<h1>Documents</h1>
	</ScrollableBox.Header>
	{#each documents.data?.pages ?? [] as documentPage, i (documents.data?.pageParams[i] ?? i)}
		{#each documentPage.items as document (document.id)}
			<a
				href={resolve(`/(main)/documents/[id]`, { id: document.id })}
				class="w-full"
			>
				<div class="flex flex-col gap-1">
					<div class="font-bold">{document.title}</div>
					<div class="text-sm text-gray-500">
						{document.snippet}
					</div>
				</div>
			</a>
		{/each}
	{/each}
	<InfiniteScroll
		hasNextPage={documents.hasNextPage}
		isFetchingNextPage={documents.isFetchingNextPage}
		fetchNextPage={() => documents.fetchNextPage()}
	/>
</ScrollableBox.Container>
