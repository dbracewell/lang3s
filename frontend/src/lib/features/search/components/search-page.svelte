<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		searchDocumentsOptions,
		searchKbEntitiesOptions,
		searchSentencesOptions,
		searchTopicsOptions,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import * as Alert from "#lib/components/ui/alert/index.ts";
	import { Badge } from "#lib/components/ui/badge/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import * as Empty from "#lib/components/ui/empty/index.ts";
	import * as Tabs from "#lib/components/ui/tabs/index.ts";
	import { PAGE_SIZE } from "#lib/features/common/constants.ts";
	import { isUnprocessableError } from "#lib/features/common/errors.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import DocumentResult from "#lib/features/search/components/document-result.svelte";
	import EntityResult from "#lib/features/search/components/entity-result.svelte";
	import SearchResults from "#lib/features/search/components/search-results.svelte";
	import SentenceResult from "#lib/features/search/components/sentence-result.svelte";
	import TopicResult from "#lib/features/search/components/topic-result.svelte";
	import {
		MAX_SEARCH_QUERY_LENGTH,
		parseSearchState,
		SEARCH_TABS,
		searchQuerySchema,
		searchStateQuery,
		type SearchState,
		type SearchTab,
	} from "#lib/features/search/schemas.ts";
	import { browser } from "$app/env";
	import { goto } from "$app/navigation";
	import { resolve } from "$app/paths";
	import { page } from "$app/state";
	import CircleAlertIcon from "@lucide/svelte/icons/circle-alert";
	import { createQuery } from "@tanstack/svelte-query";

	const TAB_LABELS: Record<SearchTab, string> = {
		documents: "Documents",
		sentences: "Sentences",
		topics: "Topics",
		entities: "Entities",
	};

	const search = $derived(parseSearchState(page.url.searchParams));
	const tooLong = $derived(!searchQuerySchema.safeParse(search.q).success);

	const text = $derived({
		q: search.q,
		mode: search.wordsOnly ? ("keyword" as const) : ("hybrid" as const),
	});
	// Searches are expensive, so they only run again when the user asks or comes back later.
	const settings = $derived({
		enabled: browser && search.q !== "" && !tooLong,
		retry: false,
		staleTime: 60_000,
		refetchOnWindowFocus: false,
	});

	/** The page to request. Tabs that are not open only need their total. */
	function paging(tab: SearchTab) {
		const offset = tab === search.tab ? search.offset : 0;
		return { cursor: Math.floor(offset / PAGE_SIZE) + 1, limit: PAGE_SIZE };
	}

	const documents = createQuery(() => ({
		...searchDocumentsOptions({
			client,
			body: {
				...paging("documents"),
				criteria: [{ type: "text", ...text }],
			},
		}),
		...settings,
	}));
	const sentences = createQuery(() => ({
		...searchSentencesOptions({
			client,
			query: { ...paging("sentences"), ...text },
		}),
		...settings,
	}));
	const topics = createQuery(() => ({
		...searchTopicsOptions({
			client,
			query: { ...paging("topics"), ...text },
		}),
		...settings,
	}));
	const entities = createQuery(() => ({
		...searchKbEntitiesOptions({
			client,
			query: { ...paging("entities"), ...text },
		}),
		...settings,
	}));
	const queries = { documents, sentences, topics, entities };

	// All searches reject the same query for the same reason. Only the document search puts the
	// position of the criterion in front.
	const rejection = $derived(
		[sentences, topics, entities, documents]
			.map((query) => query.error)
			.find(isUnprocessableError)
			?.detail.replace(/^criteria\[\d+\]: /, ""),
	);

	/** Opens the first page of the current search with `changes`. */
	function openSearch(changes: Partial<SearchState>) {
		const query = searchStateQuery({ ...search, offset: 0, ...changes });
		void goto(resolve(`/(main)/search${query}`), { reset: false });
	}
</script>

{#if search.q === ""}
	<Empty.Root>
		<Empty.Header>
			<Empty.Title>Search the corpus</Empty.Title>
			<Empty.Description>
				Type a question or a few words in the search box at the top of
				the page.
			</Empty.Description>
		</Empty.Header>
	</Empty.Root>
{:else if tooLong}
	<Alert.Root variant="destructive">
		<CircleAlertIcon />
		<Alert.Description>
			The search is too long. Use at most {MAX_SEARCH_QUERY_LENGTH} characters.
		</Alert.Description>
	</Alert.Root>
{:else}
	{#if search.wordsOnly}
		<div class="flex flex-wrap items-center gap-2 text-sm">
			Searching by words only.
			<Button
				type="button"
				variant="outline"
				size="xs"
				onclick={() => openSearch({ wordsOnly: false })}
			>
				Search by meaning too
			</Button>
		</div>
	{/if}
	{#if rejection !== undefined}
		<Alert.Root variant="destructive">
			<CircleAlertIcon />
			<Alert.Description>{sanitizeText(rejection)}</Alert.Description>
		</Alert.Root>
	{/if}
	<!-- The open tab always comes from the URL. -->
	<Tabs.Root
		bind:value={
			() => search.tab, (tab) => openSearch({ tab: tab as SearchTab })
		}
		activationMode="manual"
		class="min-h-0 flex-1"
	>
		<!-- The height is auto because the scrollbar on narrow screens takes space from a fixed height. -->
		<Tabs.List
			aria-label="Search results"
			class="max-w-full justify-start overflow-x-auto overflow-y-hidden group-data-horizontal/tabs:h-auto"
		>
			{#each SEARCH_TABS as tab (tab)}
				{@const total = queries[tab].data?.total}
				<Tabs.Trigger value={tab}>
					{TAB_LABELS[tab]}
					{#if total !== undefined}
						<Badge variant="secondary">
							{total.toLocaleString()}
						</Badge>
					{/if}
				</Tabs.Trigger>
			{/each}
		</Tabs.List>
		{#if rejection === undefined}
			<Tabs.Content
				value={search.tab}
				class="flex min-h-0 flex-col"
			>
				<SearchResults
					{search}
					query={queries[search.tab]}
					onWordsOnly={() => openSearch({ wordsOnly: true })}
				>
					{#if search.tab === "documents"}
						{#each documents.data?.items as document (document.id)}
							<li>
								<DocumentResult {document} />
							</li>
						{/each}
					{:else if search.tab === "sentences"}
						{#each sentences.data?.items as sentence (sentence.id)}
							<li>
								<SentenceResult {sentence} />
							</li>
						{/each}
					{:else if search.tab === "topics"}
						{#each topics.data?.items as topic (topic.name)}
							<li>
								<TopicResult {topic} />
							</li>
						{/each}
					{:else}
						{#each entities.data?.items as entity (entity.id)}
							<li>
								<EntityResult {entity} />
							</li>
						{/each}
					{/if}
				</SearchResults>
			</Tabs.Content>
		{/if}
	</Tabs.Root>
{/if}
