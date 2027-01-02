<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		documentsGetOneOptions,
		kbGetEntityOptions,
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
	import {
		isNotFoundError,
		isUnprocessableError,
	} from "#lib/features/common/errors.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import CriteriaField from "#lib/features/search/components/criteria-field.svelte";
	import CriteriaList from "#lib/features/search/components/criteria-list.svelte";
	import DocumentResult from "#lib/features/search/components/document-result.svelte";
	import EntityResult from "#lib/features/search/components/entity-result.svelte";
	import SearchResults from "#lib/features/search/components/search-results.svelte";
	import SentenceResult from "#lib/features/search/components/sentence-result.svelte";
	import TopicResult from "#lib/features/search/components/topic-result.svelte";
	import {
		addCriterion,
		criterionKey,
		isFull,
		listCriteria,
		MAX_SEARCH_CRITERIA,
		MAX_SEARCH_QUERY_LENGTH,
		parseRejection,
		parseSearchState,
		removeCriterion,
		requireCriterion,
		SEARCH_TABS,
		searchQuerySchema,
		searchStateQuery,
		toApiCriteria,
		type SearchCriterion,
		type SearchState,
		type SearchTab,
	} from "#lib/features/search/schemas.ts";
	import { browser } from "$app/env";
	import { goto } from "$app/navigation";
	import { resolve } from "$app/paths";
	import { page } from "$app/state";
	import CircleAlertIcon from "@lucide/svelte/icons/circle-alert";
	import { createQueries, createQuery } from "@tanstack/svelte-query";
	import { tick } from "svelte";

	const TAB_LABELS: Record<SearchTab, string> = {
		documents: "Documents",
		sentences: "Sentences",
		topics: "Topics",
		entities: "Entities",
	};
	const KIND_LABELS: Record<SearchCriterion["type"], string> = {
		text: "Text",
		topic: "Topic",
		kb_entity: "KB entity",
		similar_document: "Similar to document",
		similar_sentence: "Similar to sentence",
	};

	const search = $derived(parseSearchState(page.url.searchParams));
	const tooLong = $derived(!searchQuerySchema.safeParse(search.q).success);
	/** All criteria, in the order in which the API numbers them. */
	const criteria = $derived(listCriteria(search));
	const tooMany = $derived(criteria.length > MAX_SEARCH_CRITERIA);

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
				criteria: toApiCriteria(criteria, text.mode),
			},
		}),
		...settings,
		enabled: browser && criteria.length > 0 && !tooMany && !tooLong,
		// The response names criteria by their position in this list.
		select: (data) => ({ ...data, criteria }),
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

	/** For the requests that only load the names of criteria. */
	const nameSettings = {
		retry: (failures: number, error: unknown) =>
			failures < 3 && !isNotFoundError(error),
		staleTime: 60_000,
		refetchOnWindowFocus: false,
	};
	const kbEntities = createQueries(() => ({
		queries: search.criteria
			.filter((criterion) => criterion.type === "kb_entity")
			.map(({ kbEntityId }) => ({
				...kbGetEntityOptions({ client, path: { kb_id: kbEntityId } }),
				...nameSettings,
			})),
	}));
	const kbEntitiesById = $derived(
		new Map(kbEntities.map(({ data }) => [data?.id, data])),
	);

	const examples = createQueries(() => ({
		queries: [
			...new Set(
				search.criteria.flatMap((criterion) =>
					"documentId" in criterion ? criterion.documentId : [],
				),
			),
		].map((documentId) => ({
			...documentsGetOneOptions({
				client,
				path: { document_id: documentId },
			}),
			...nameSettings,
		})),
	}));
	const examplesById = $derived(
		new Map(examples.map(({ data }) => [data?.id, data])),
	);

	/** The kind of a criterion, with the type of a KB entity if it is known, because names are not unique. */
	function criterionKind(criterion: SearchCriterion): string {
		const kind = KIND_LABELS[criterion.type];
		const entity =
			criterion.type === "kb_entity"
				? kbEntitiesById.get(criterion.kbEntityId)
				: undefined;
		return entity
			? `${kind} (${sanitizeText(entity.ontology_name)})`
			: kind;
	}

	/** The text or name of a criterion, or the id if the name is not known. */
	function criterionName(criterion: SearchCriterion): string {
		switch (criterion.type) {
			case "text":
				return sanitizeText(criterion.q);
			case "topic":
				return sanitizeText(criterion.name);
			case "kb_entity":
				return sanitizeText(
					kbEntitiesById.get(criterion.kbEntityId)?.canonical_name ??
						String(criterion.kbEntityId),
				);
			case "similar_document":
				return sanitizeText(
					examplesById.get(criterion.documentId)?.title ??
						criterion.documentId,
				);
			case "similar_sentence":
				return sanitizeText(
					examplesById
						.get(criterion.documentId)
						?.text.annotations?.find(
							({ id, type_ }) =>
								type_ === "sentence" &&
								id === criterion.sentenceId,
						)?.content ?? criterion.sentenceId,
				);
		}
	}

	const documentRejection = $derived(
		[documents.error]
			.filter(isUnprocessableError)
			.map((error) => parseRejection(error?.detail ?? ""))[0],
	);
	// All searches reject the text of the search box for the same reason.
	const textRejection = $derived(
		[sentences, topics, entities]
			.map((query) => query.error)
			.find(isUnprocessableError)?.detail ??
			(search.q !== "" && documentRejection?.position === 0
				? documentRejection.message
				: undefined),
	);

	function criterionError(position: number): string | undefined {
		if (position === 0 && textRejection !== undefined) return textRejection;
		return documentRejection?.position === position
			? documentRejection.message
			: undefined;
	}

	const items = $derived(
		criteria.map((criterion, position) => {
			const error = criterionError(position);
			return {
				key: criterionKey(criterion),
				kind: criterionKind(criterion),
				name: criterionName(criterion),
				required: criterion.required,
				notFound: !!documents.data?.missing.includes(position),
				error: error === undefined ? undefined : sanitizeText(error),
			};
		}),
	);
	const requiredMissing = $derived(
		!!documents.data?.criteria.some(
			({ required }, position) =>
				required && documents.data?.missing.includes(position),
		),
	);

	/** The criteria that a document matched, if the search had more than one. */
	function matches(matched: number[]) {
		const sent = documents.data?.criteria ?? [];
		if (sent.length < 2) return [];
		return sent
			.filter((_, position) => matched.includes(position))
			.map((criterion) => ({
				key: criterionKey(criterion),
				label: `${criterionKind(criterion)}: ${criterionName(criterion)}`,
			}));
	}

	let list = $state<CriteriaList>();
	let field = $state<CriteriaField>();

	/** Opens the first page of the current search with `changes`. */
	function openSearch(changes: Partial<SearchState>): Promise<void> {
		const query = searchStateQuery({ ...search, offset: 0, ...changes });
		return goto(resolve(`/(main)/search${query}`), { reset: false });
	}

	/** Changes the criteria. If that removes or disables the focused element, focuses the criterion at `position`. */
	async function changeCriteria(
		changes: Partial<SearchState>,
		position: number,
	) {
		await openSearch(changes);
		await tick();
		const focused = document.activeElement;
		if (
			focused &&
			focused !== document.body &&
			!focused.matches(":disabled")
		) {
			return;
		}
		if (list) list.focus(position);
		else field?.focus();
	}

	function add(criterion: SearchCriterion) {
		const next = addCriterion(search, criterion);
		if (next === search) return;
		void changeCriteria({ criteria: next.criteria }, criteria.length);
	}
</script>

<CriteriaField
	bind:this={field}
	full={isFull(search)}
	onAdd={add}
/>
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
{#if criteria.length === 0}
	<Empty.Root>
		<Empty.Header>
			<Empty.Title>Search the corpus</Empty.Title>
			<Empty.Description>
				Type a question or a few words in the search box at the top of
				the page, or add topics, KB entities and texts to find
				documents. To find documents like one you are reading, or like
				one of its sentences, use the "Find similar" links there.
			</Empty.Description>
		</Empty.Header>
	</Empty.Root>
{:else}
	<CriteriaList
		bind:this={list}
		{items}
		onRequire={(position, required) =>
			openSearch(requireCriterion(search, position, required))}
		onRemove={(position) =>
			changeCriteria(removeCriterion(search, position), position)}
		onRemoveAll={() =>
			changeCriteria({ q: "", required: false, criteria: [] }, 0)}
	/>
	{#if tooLong}
		<Alert.Root variant="destructive">
			<CircleAlertIcon />
			<Alert.Description>
				The search is too long. Use at most {MAX_SEARCH_QUERY_LENGTH} characters.
			</Alert.Description>
		</Alert.Root>
	{:else}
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
			{#if textRejection === undefined}
				<Tabs.Content
					value={search.tab}
					class="flex min-h-0 flex-col"
				>
					{#if search.tab !== "documents" && search.q === ""}
						<Empty.Root>
							<Empty.Header>
								<Empty.Title>Text needed</Empty.Title>
								<Empty.Description>
									To search the {search.tab}, type text in the
									search box at the top of the page. The other
									criteria are only used for documents.
								</Empty.Description>
							</Empty.Header>
						</Empty.Root>
					{:else if search.tab === "documents" && tooMany}
						<Empty.Root>
							<Empty.Header>
								<Empty.Title>Too many criteria</Empty.Title>
								<Empty.Description>
									Documents can be searched with up to {MAX_SEARCH_CRITERIA}
									criteria. Remove one to see results.
								</Empty.Description>
							</Empty.Header>
						</Empty.Root>
					{:else if search.tab === "documents" && documentRejection}
						<Alert.Root variant="destructive">
							<CircleAlertIcon />
							<Alert.Description>
								{#if items.some(({ error }) => error !== undefined)}
									Could not search the documents because of
									the error in the list of criteria. Remove
									that text to search again.
								{:else}
									{sanitizeText(documentRejection.message)}
								{/if}
							</Alert.Description>
						</Alert.Root>
					{:else}
						{#if search.tab !== "documents" && search.criteria.length > 0}
							<p class="pb-2 text-sm text-muted-foreground">
								Only the text of the search box is used here.
								The other criteria are used for documents.
							</p>
						{/if}
						<SearchResults
							{search}
							requiredMissing={search.tab === "documents" &&
								requiredMissing}
							query={queries[search.tab]}
							onWordsOnly={() => openSearch({ wordsOnly: true })}
						>
							{#if search.tab === "documents"}
								{#each documents.data?.items as document (document.id)}
									<li>
										<DocumentResult
											{document}
											matches={matches(document.matched)}
										/>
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
										<TopicResult
											{topic}
											{search}
											onAdd={add}
										/>
									</li>
								{/each}
							{:else}
								{#each entities.data?.items as entity (entity.id)}
									<li>
										<EntityResult
											{entity}
											{search}
											onAdd={add}
										/>
									</li>
								{/each}
							{/if}
						</SearchResults>
					{/if}
				</Tabs.Content>
			{/if}
		</Tabs.Root>
	{/if}
{/if}
