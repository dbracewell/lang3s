<script lang="ts">
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import * as Tabs from "#lib/components/ui/tabs/index.ts";
	import EntityList from "#lib/features/analytics/components/entity-list.svelte";
	import { queryParameters } from "sveltekit-search-params";
	const EntityPageTabs = ["entities", "topics", "metadata"] as const;
	type EntityPageTabsType = (typeof EntityPageTabs)[number];

	const params = queryParameters({
		tab: {
			encode: (value: EntityPageTabsType) => value,
			decode: (value: string | null) => {
				if (
					value != null &&
					(EntityPageTabs as readonly string[]).includes(value)
				)
					return value;
				return "entities";
			},
			defaultValue: "entities" as EntityPageTabsType,
		},
	});
</script>

<ScrollableBox.Container>
	<ScrollableBox.Header>
		<h1>Entities</h1>
		<p class="pageSubheading">
			The entities (real-world objects, e.g. people, places,
			organizations, dates, etc.) mentioned in the corpus
		</p>
	</ScrollableBox.Header>
	<Tabs.Root
		class="flex min-h-0 flex-1 flex-col"
		value={params.tab}
	>
		<Tabs.TabsList class="border-b">
			<Tabs.TabsTrigger
				value="entities"
				onclick={() => {
					params.tab = "entities";
				}}>Entity List</Tabs.TabsTrigger
			>
			<Tabs.TabsTrigger
				value="topics"
				onclick={() => {
					params.tab = "topics";
				}}>Topics</Tabs.TabsTrigger
			>
			<Tabs.TabsTrigger
				value="metadata"
				onclick={() => {
					params.tab = "metadata";
				}}>Metadata</Tabs.TabsTrigger
			>
		</Tabs.TabsList>
		<Tabs.Content
			value="entities"
			class="flex flex-1 flex-col overflow-hidden"
		>
			<EntityList />
		</Tabs.Content>
		<Tabs.Content
			value="topics"
			class="flex-1"
		>
			<p>Topics content goes here.</p>
		</Tabs.Content>
		<Tabs.Content
			value="metadata"
			class="flex-1"
		>
			<p>Metadata content goes here.</p>
		</Tabs.Content>
	</Tabs.Root>
</ScrollableBox.Container>
