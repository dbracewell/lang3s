<script lang="ts">
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import { CountsExplorer } from "#lib/features/analytics/index.ts";
</script>

<ScrollableBox.Container class="m-1">
	<ScrollableBox.Header>
		<h1>Counts</h1>
		<p class="pageSubheading">
			Count ontology nodes and metadata values by mention, sentence or
			document
		</p>
	</ScrollableBox.Header>
	<CountsExplorer />
</ScrollableBox.Container>
