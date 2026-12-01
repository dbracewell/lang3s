<script lang="ts">
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import { AnnotationCountsExplorer } from "#lib/features/analytics/index.ts";
</script>

<ScrollableBox.Container class="m-1">
	<ScrollableBox.Header>
		<h1>Annotation Counts</h1>
		<p class="pageSubheading">
			Group and filter published annotation counts
		</p>
	</ScrollableBox.Header>
	<AnnotationCountsExplorer />
</ScrollableBox.Container>
