<script lang="ts">
	import FileTextIcon from "@lucide/svelte/icons/file-text";
	import { createQuery } from "@tanstack/svelte-query";
	import { resolve } from "$app/paths";
	import { client } from "#lib/api.ts";
	import {
		analyticsKbNetworkOptions,
		analyticsOverviewOptions,
		analyticsQueryOptions,
		analyticsTopicEntityMatrixOptions,
		analyticsTypeBreakdownOptions,
		kbListEntitiesOptions,
	} from "#lib/clients/core/@tanstack/svelte-query.gen.ts";
	import {
		BarChart,
		ChartPanel,
		Heatmap,
		NetworkGraph,
		StatTile,
		Treemap,
	} from "#lib/components/charts/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import * as Empty from "#lib/components/ui/empty/index.ts";
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	import { documentFilterQuery } from "#lib/features/common/document-filters.ts";
	import CoverageList from "#lib/features/overview/components/coverage-list.svelte";
	import StartHere from "#lib/features/overview/components/start-here.svelte";
	import {
		entityItems,
		matrixAxes,
		matrixCells,
		networkEdges,
		networkNodes,
		panelStatus,
		startingPoints,
		topicItems,
		typeNodes,
	} from "#lib/features/overview/overview.ts";

	const user = getUserContext();

	const totalsQuery = createQuery(() => analyticsOverviewOptions({ client }));
	const topicsQuery = createQuery(() =>
		analyticsQueryOptions({
			client,
			query: { category: "topic", value: "sentence_count", limit: 10 },
		}),
	);
	const entitiesQuery = createQuery(() =>
		kbListEntitiesOptions({
			client,
			query: { order_by: "mention_count", limit: 10 },
		}),
	);
	const entityTypesQuery = createQuery(() =>
		analyticsTypeBreakdownOptions({ client, query: { kind: "entity" } }),
	);
	const eventTypesQuery = createQuery(() =>
		analyticsTypeBreakdownOptions({ client, query: { kind: "event" } }),
	);
	const networkQuery = createQuery(() =>
		analyticsKbNetworkOptions({ client }),
	);
	const matrixQuery = createQuery(() =>
		analyticsTopicEntityMatrixOptions({ client }),
	);

	const totals = $derived(totalsQuery.data);
	// A corpus without documents replaces the whole page, so these panels are never empty.
	const totalsStatus = $derived(panelStatus(totalsQuery, () => false));
	const topicHref = (topic: string) =>
		resolve(`/(main)/documents${documentFilterQuery({ topic })}`);
	const topics = $derived(
		topicItems(topicsQuery.data?.items ?? [], topicHref),
	);
	const entityHref = (id: number) =>
		resolve("/(main)/kb/[id]", { id: String(id) });
	const entities = $derived(
		entityItems(entitiesQuery.data?.items ?? [], entityHref),
	);
	const entityTypeHref = (path: string) => {
		const nodes = encodeURIComponent(JSON.stringify([path]));
		return resolve(`/(main)/kb?nodes=${nodes}`);
	};
	const entityTypes = $derived(
		typeNodes(entityTypesQuery.data ?? [], entityTypeHref),
	);
	const eventTypes = $derived(typeNodes(eventTypesQuery.data ?? []));
	const entityNodes = $derived(
		networkNodes(networkQuery.data?.nodes ?? [], entityHref),
	);
	const entityEdges = $derived(networkEdges(networkQuery.data?.edges ?? []));
	const matrix = $derived(
		matrixQuery.data ?? { topics: [], entities: [], cells: [] },
	);
	const { rows, columns } = $derived(matrixAxes(matrix));
	const sharedSentences = $derived(
		matrixCells(matrix, (topic, kbId) =>
			resolve(`/(main)/documents${documentFilterQuery({ topic, kbId })}`),
		),
	);
	const points = $derived(
		startingPoints(
			{
				topics: topicsQuery.data?.items,
				entities: entitiesQuery.data?.items,
				network: networkQuery.data,
				entityTypes: entityTypesQuery.data,
			},
			{
				topic: topicHref,
				entity: entityHref,
				entityType: entityTypeHref,
			},
		),
	);
	const suggestions = $derived(
		(
			[
				["topic", topicsQuery],
				["entity", entitiesQuery],
				["pair", networkQuery],
				["type", entityTypesQuery],
			] as const
		).map(([id, { data, isError }]) => ({
			id,
			point: points.find((point) => point.id === id),
			loading: panelStatus({ data, isError }, () => false) === "loading",
		})),
	);
</script>

<!-- For "Corpus size", which the tiles replace once the totals are loaded. -->
{#snippet noContent()}{/snippet}

<div class="@container flex flex-1 flex-col gap-4">
	<h1 class="text-2xl font-bold tracking-tight">Corpus overview</h1>

	{#if totals?.document_count === 0}
		<Empty.Root>
			<Empty.Header>
				<Empty.Media variant="icon"><FileTextIcon /></Empty.Media>
				<Empty.Title>No analysed documents yet</Empty.Title>
				<Empty.Description>
					Topics, entities and events appear here once documents have
					been analysed.
				</Empty.Description>
			</Empty.Header>
			{#if user.can("job:create")}
				<Empty.Content>
					<Button href={resolve("/(main)/system/jobs")}>
						Add documents
					</Button>
				</Empty.Content>
			{/if}
		</Empty.Root>
	{:else}
		{#if totals}
			<div
				class="grid grid-cols-1 gap-4 @[19rem]:grid-cols-2 @[49rem]:grid-cols-4"
			>
				<StatTile
					label="Documents"
					value={totals.document_count}
					href={resolve("/(main)/documents")}
				/>
				<StatTile
					label="Sentences"
					value={totals.sentence_count}
				/>
				<StatTile
					label="Entities"
					value={totals.kb_entity_count}
					secondary={`${totals.entity_mention_count.toLocaleString()} mentions`}
					href={resolve("/(main)/kb")}
				/>
				<StatTile
					label="Events"
					value={totals.event_mention_count}
				/>
			</div>
		{:else}
			<ChartPanel
				title="Corpus size"
				status={totalsStatus}
				errorMessage="Could not load the corpus size."
				onRetry={() => totalsQuery.refetch()}
				children={noContent}
			/>
		{/if}

		<StartHere {suggestions} />

		<div class="grid grid-cols-1 items-start gap-4 @[49rem]:grid-cols-2">
			<ChartPanel
				title="Top topics"
				description="By number of sentences"
				status={panelStatus(
					topicsQuery,
					({ items }) => items.length === 0,
				)}
				emptyMessage="No topics yet."
				errorMessage="Could not load topics."
				onRetry={() => topicsQuery.refetch()}
			>
				<BarChart
					items={topics}
					label="Top topics"
				/>
			</ChartPanel>
			<ChartPanel
				title="Top entities"
				description="By number of mentions"
				status={panelStatus(
					entitiesQuery,
					({ items }) => items.length === 0,
				)}
				emptyMessage="No KB entities yet."
				errorMessage="Could not load KB entities."
				onRetry={() => entitiesQuery.refetch()}
			>
				<BarChart
					items={entities}
					label="Top entities"
				/>
			</ChartPanel>
			<ChartPanel
				title="Entity types"
				description="By number of mentions"
				status={panelStatus(
					entityTypesQuery,
					(nodes) => nodes.length === 0,
				)}
				emptyMessage="No entity types yet."
				errorMessage="Could not load entity types."
				onRetry={() => entityTypesQuery.refetch()}
			>
				<Treemap
					nodes={entityTypes}
					label="Entity types"
				/>
			</ChartPanel>
			<ChartPanel
				title="Event types"
				description="Mapped events, by number of mentions"
				status={panelStatus(
					eventTypesQuery,
					(nodes) => nodes.length === 0,
				)}
				emptyMessage="No mapped events yet."
				errorMessage="Could not load event types."
				onRetry={() => eventTypesQuery.refetch()}
			>
				<Treemap
					nodes={eventTypes}
					label="Event types"
				/>
			</ChartPanel>
			<div class="@[49rem]:col-span-2">
				<ChartPanel
					title="Entity network"
					description="Top KB entities, joined when they share at least 2 sentences"
					status={panelStatus(
						networkQuery,
						({ edges }) => edges.length === 0,
					)}
					emptyMessage="No connected entities yet."
					errorMessage="Could not load the entity network."
					onRetry={() => networkQuery.refetch()}
				>
					<NetworkGraph
						nodes={entityNodes}
						edges={entityEdges}
						label="Entity network"
					/>
				</ChartPanel>
			</div>
			<div class="@[49rem]:col-span-2">
				<ChartPanel
					title="Topics and entities"
					description="Number of sentences that mention the entity and have the topic"
					status={panelStatus(
						matrixQuery,
						({ cells }) => cells.length === 0,
					)}
					emptyMessage="No topics with KB entities yet."
					errorMessage="Could not load topics and entities."
					onRetry={() => matrixQuery.refetch()}
				>
					<Heatmap
						{rows}
						{columns}
						cells={sharedSentences}
						label="Topics and entities"
						emptyLabel="No shared sentences"
					/>
				</ChartPanel>
			</div>
			<div class="@[49rem]:col-span-2">
				<ChartPanel
					title="Coverage"
					status={totalsStatus}
					errorMessage="Could not load coverage."
					onRetry={() => totalsQuery.refetch()}
				>
					{#if totals}
						<CoverageList {totals} />
					{/if}
				</ChartPanel>
			</div>
		</div>
	{/if}
</div>
