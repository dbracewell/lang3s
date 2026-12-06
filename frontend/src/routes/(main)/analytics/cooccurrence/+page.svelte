<script lang="ts">
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import { CooccurrenceExplorer } from "#lib/features/analytics/index.ts";
</script>

<ScrollableBox.Container class="m-1">
	<ScrollableBox.Header>
		<h1>Co-occurrence</h1>
		<p class="pageSubheading">
			See how often ontology nodes, metadata values and topics appear
			together, by mention, sentence or document
		</p>
	</ScrollableBox.Header>
	<CooccurrenceExplorer />
</ScrollableBox.Container>
