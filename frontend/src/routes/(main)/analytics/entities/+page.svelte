<script lang="ts">
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import EntityList from "#lib/features/analytics/components/entity-list.svelte";
</script>

<ScrollableBox.Container>
	<ScrollableBox.Header>
		<h1>Entities</h1>
		<p class="pageSubheading">
			The entities (real-world objects, e.g. people, places,
			organizations, dates, etc.) mentioned in the corpus
		</p>
	</ScrollableBox.Header>
	<EntityList />
</ScrollableBox.Container>
