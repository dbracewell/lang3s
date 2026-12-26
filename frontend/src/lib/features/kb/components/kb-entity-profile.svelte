<script lang="ts">
	import { client } from "#lib/api.ts";
	import {
		kbGetEntityEventsOptions,
		kbGetEntityOptions,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import OffsetPagination from "#lib/components/offset-pagination.svelte";
	import * as Alert from "#lib/components/ui/alert/index.ts";
	import { Badge } from "#lib/components/ui/badge/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import * as Card from "#lib/components/ui/card/index.ts";
	import { Skeleton } from "#lib/components/ui/skeleton/index.ts";
	import * as Table from "#lib/components/ui/table/index.ts";
	import * as Tabs from "#lib/components/ui/tabs/index.ts";
	import { PAGE_SIZE } from "#lib/features/common/constants.ts";
	import { documentFilterQuery } from "#lib/features/common/document-filters.ts";
	import { isNotFoundError } from "#lib/features/common/errors.ts";
	import {
		sanitizeOffsetParam,
		sanitizeText,
	} from "#lib/features/common/sanitizers.ts";
	import { kbOffsetToPage } from "#lib/features/kb/schemas.ts";
	import { getOntologyBadgeClass } from "#lib/features/kb/types.ts";
	import { cn } from "#lib/utils.ts";
	import { resolve } from "$app/paths";
	import { page } from "$app/state";
	import ArrowLeftIcon from "@lucide/svelte/icons/arrow-left";
	import FileTextIcon from "@lucide/svelte/icons/file-text";
	import { createQuery } from "@tanstack/svelte-query";

	interface Props {
		kbId: number;
	}

	let { kbId }: Props = $props();

	const COMPACT_ALIAS_LIMIT = 10;

	let activeTab = $state("overview");
	let expandedAliasesForKbId = $state<number | null>(null);
	const showAllAliases = $derived(expandedAliasesForKbId === kbId);

	const eventsOffset = $derived(
		sanitizeOffsetParam(page.url.searchParams.get("events_offset")),
	);

	const profileQuery = createQuery(() =>
		kbGetEntityOptions({
			client,
			path: { kb_id: kbId },
		}),
	);

	const eventsQuery = createQuery(() => ({
		...kbGetEntityEventsOptions({
			client,
			path: { kb_id: kbId },
			query: {
				cursor: kbOffsetToPage(eventsOffset, PAGE_SIZE),
				limit: PAGE_SIZE,
			},
		}),
		enabled: profileQuery.isSuccess,
	}));
</script>

<div class="flex min-h-0 flex-1 flex-col gap-4 overflow-auto">
	<div class="shrink-0">
		<Button
			variant="ghost"
			size="sm"
			href="/kb"
		>
			<ArrowLeftIcon data-icon="inline-start" />
			Back to Knowledge Base
		</Button>
	</div>

	{#if profileQuery.isPending}
		<div class="flex flex-col gap-4">
			<Skeleton class="h-28 w-full" />
			<div class="grid grid-cols-1 gap-4 md:grid-cols-2">
				<Skeleton class="h-48 w-full" />
				<Skeleton class="h-48 w-full" />
			</div>
			<Skeleton class="h-40 w-full" />
		</div>
	{:else if profileQuery.isError}
		<div class="flex flex-1 items-center justify-center p-4">
			<Alert.Root
				variant={isNotFoundError(profileQuery.error)
					? "default"
					: "destructive"}
				class="max-w-lg"
			>
				<Alert.Title>
					{isNotFoundError(profileQuery.error)
						? "Entity not found"
						: "Failed to load entity profile"}
				</Alert.Title>
				<Alert.Description>
					{isNotFoundError(profileQuery.error)
						? "This Knowledge Base entity does not exist or may have been removed in a rebuild."
						: "Could not load this Knowledge Base entity. Please try again."}
				</Alert.Description>
			</Alert.Root>
		</div>
	{:else if profileQuery.data}
		{@const entity = profileQuery.data}
		{@const aliases = entity.aliases ?? []}
		{@const hasMoreAliases = aliases.length > COMPACT_ALIAS_LIMIT}
		{@const visibleAliases =
			hasMoreAliases && !showAllAliases
				? aliases.slice(0, COMPACT_ALIAS_LIMIT)
				: aliases}
		{@const coOccurring = entity.co_occurring_entities ?? []}
		{@const linkedDocs = entity.linked_documents ?? []}
		{@const sampleSentences = entity.sample_sentences ?? []}

		<Card.Root
			class="shrink-0"
			data-testid="kb-entity-header-card"
		>
			<Card.Header>
				<div class="flex flex-wrap items-center gap-3">
					<Card.Title>
						<h1 class="text-2xl font-bold tracking-tight">
							{entity.canonical_name}
						</h1>
					</Card.Title>
					<Badge
						variant="outline"
						class={cn(
							"text-black",
							getOntologyBadgeClass(entity.color),
						)}
					>
						{entity.ontology_name}
					</Badge>
				</div>
				<Card.Description>
					<div class="flex flex-wrap items-center gap-4 pt-1 text-sm">
						<span>
							<strong class="text-foreground">
								{entity.mention_count.toLocaleString()}
							</strong>
							mentions
						</span>
						<span>
							<strong class="text-foreground">
								{entity.document_count.toLocaleString()}
							</strong>
							documents
						</span>
						{#if aliases.length > 0}
							<span class="flex flex-wrap items-center gap-1.5">
								<span>Aliases:</span>
								{#each visibleAliases as alias (alias)}
									<Badge variant="secondary">{alias}</Badge>
								{/each}
								{#if hasMoreAliases}
									<Button
										variant="ghost"
										size="sm"
										type="button"
										class="h-6 px-2 text-xs"
										onclick={() => {
											expandedAliasesForKbId =
												showAllAliases ? null : kbId;
										}}
									>
										{showAllAliases
											? "Show fewer"
											: `Show all ${aliases.length} aliases`}
									</Button>
								{/if}
							</span>
						{/if}
					</div>
				</Card.Description>
			</Card.Header>
		</Card.Root>

		<Tabs.Root
			bind:value={activeTab}
			class="flex flex-1 flex-col gap-4"
		>
			<Tabs.List class="w-fit">
				<Tabs.Trigger value="overview">Overview</Tabs.Trigger>
				<Tabs.Trigger value="events">Events</Tabs.Trigger>
			</Tabs.List>

			<Tabs.Content
				value="overview"
				class="flex flex-col gap-4"
			>
				<div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
					<Card.Root>
						<Card.Header>
							<Card.Title>Top Co-occurring Entities</Card.Title>
							<Card.Description>
								Entities frequently mentioned in the same
								sentences
							</Card.Description>
						</Card.Header>
						<Card.Content>
							{#if coOccurring.length === 0}
								<p class="text-sm text-muted-foreground">
									No co-occurring entities recorded.
								</p>
							{:else}
								<ul class="flex flex-col gap-2">
									{#each coOccurring as co (co.id)}
										<li
											class="flex items-center justify-between gap-2 rounded-md border px-3 py-2"
										>
											<div
												class="flex items-center gap-2"
											>
												<a
													href={resolve(
														"/(main)/kb/[id]",
														{
															id: String(co.id),
														},
													)}
													class="font-medium hover:underline"
												>
													{co.canonical_name}
												</a>
												<Badge
													variant="outline"
													class={cn(
														"text-black",
														getOntologyBadgeClass(
															co.color,
														),
													)}
												>
													{co.ontology_name}
												</Badge>
											</div>
											<span
												class="text-xs text-muted-foreground tabular-nums"
											>
												{co.shared_sentence_count} shared
											</span>
										</li>
									{/each}
								</ul>
							{/if}
						</Card.Content>
					</Card.Root>

					<Card.Root>
						<Card.Header>
							<Card.Title>Linked Documents</Card.Title>
							<Card.Description>
								Documents mentioning this entity
							</Card.Description>
							<Card.Action>
								<Button
									variant="outline"
									size="sm"
									href={resolve(
										`/(main)/documents${documentFilterQuery({ kbId })}`,
									)}
								>
									View all documents
								</Button>
							</Card.Action>
						</Card.Header>
						<Card.Content>
							{#if linkedDocs.length === 0}
								<p class="text-sm text-muted-foreground">
									No linked documents found.
								</p>
							{:else}
								<ul class="flex flex-col gap-2">
									{#each linkedDocs as doc (doc.document_id)}
										<li
											class="flex items-center justify-between gap-2 rounded-md border px-3 py-2"
										>
											<a
												href={resolve(
													"/(main)/documents/[id]",
													{
														id: doc.document_id,
													},
												)}
												class="flex items-center gap-2 truncate font-medium hover:underline"
											>
												<FileTextIcon
													class="size-4 shrink-0 text-muted-foreground"
													aria-hidden="true"
												/>
												<span class="truncate">
													{doc.title}
												</span>
											</a>
											<span
												class="shrink-0 text-xs text-muted-foreground tabular-nums"
											>
												{doc.mention_count} mentions
											</span>
										</li>
									{/each}
								</ul>
							{/if}
						</Card.Content>
					</Card.Root>
				</div>

				<Card.Root>
					<Card.Header>
						<Card.Title>Sample Sentences</Card.Title>
						<Card.Description>
							Example mentions across the corpus
						</Card.Description>
					</Card.Header>
					<Card.Content>
						{#if sampleSentences.length === 0}
							<p class="text-sm text-muted-foreground">
								No sample sentences available.
							</p>
						{:else}
							<ul class="flex flex-col gap-3">
								{#each sampleSentences as sample (sample.sentence_id)}
									<li
										class="flex flex-col gap-1 rounded-md border p-3"
									>
										<p class="text-sm leading-relaxed">
											{sanitizeText(sample.content)}
										</p>
										<div
											class="text-xs text-muted-foreground"
										>
											From
											<a
												href={resolve(
													"/(main)/documents/[id]",
													{
														id: sample.document_id,
													},
												)}
												class="font-medium hover:underline"
											>
												{sample.document_title}
											</a>
										</div>
									</li>
								{/each}
							</ul>
						{/if}
					</Card.Content>
				</Card.Root>
			</Tabs.Content>

			<Tabs.Content
				value="events"
				class="flex flex-col gap-4"
			>
				<Card.Root>
					<Card.Header>
						<Card.Title>Events</Card.Title>
						<Card.Description>
							Events where this entity participates as an argument
						</Card.Description>
					</Card.Header>
					<Card.Content class="flex flex-col gap-4">
						{#if eventsQuery.isPending}
							<div class="flex flex-col gap-2">
								<Skeleton class="h-10 w-full" />
								<Skeleton class="h-8 w-full" />
								<Skeleton class="h-8 w-full" />
							</div>
						{:else if eventsQuery.isError}
							<Alert.Root variant="destructive">
								<Alert.Title>Failed to load events</Alert.Title>
								<Alert.Description>
									Could not load events for this entity.
								</Alert.Description>
							</Alert.Root>
						{:else if eventsQuery.data}
							{@const eventItems = eventsQuery.data.items}
							{@const totalEvents = eventsQuery.data.total ?? 0}

							{#if totalEvents === 0 || eventItems.length === 0}
								<p class="text-sm text-muted-foreground">
									No events recorded for this entity.
								</p>
							{:else}
								<Table.Root>
									<Table.Header>
										<Table.Row>
											<Table.Head scope="col">
												Predicate
											</Table.Head>
											<Table.Head scope="col">
												Role
											</Table.Head>
											<Table.Head scope="col">
												Mention
											</Table.Head>
											<Table.Head scope="col">
												Sentence
											</Table.Head>
										</Table.Row>
									</Table.Header>
									<Table.Body>
										{#each eventItems as evt (`${evt.event_id}-${evt.mention_id}-${evt.role}`)}
											<Table.Row>
												<Table.Cell class="font-medium">
													{evt.predicate}
												</Table.Cell>
												<Table.Cell>
													<Badge variant="secondary">
														{evt.role}
													</Badge>
												</Table.Cell>
												<Table.Cell>
													{sanitizeText(
														evt.mention_text,
													)}
												</Table.Cell>
												<Table.Cell class="max-w-xl">
													<p class="text-sm">
														{sanitizeText(
															evt.sentence_content,
														)}
													</p>
													<a
														href={resolve(
															"/(main)/documents/[id]",
															{
																id: evt.document_id,
															},
														)}
														class="text-xs text-muted-foreground hover:underline"
													>
														View document
													</a>
												</Table.Cell>
											</Table.Row>
										{/each}
									</Table.Body>
								</Table.Root>
								<div
									class="flex items-center justify-between gap-4 border-t pt-2"
								>
									<span class="text-sm text-muted-foreground">
										{totalEvents.toLocaleString()} total
									</span>
									<OffsetPagination
										total={totalEvents}
										offset={eventsOffset}
										perPage={PAGE_SIZE}
										param="events_offset"
										class="mx-0 w-auto"
									/>
								</div>
							{/if}
						{/if}
					</Card.Content>
				</Card.Root>
			</Tabs.Content>
		</Tabs.Root>
	{/if}
</div>
