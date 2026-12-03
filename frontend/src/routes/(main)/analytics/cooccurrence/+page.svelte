<script lang="ts">
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import { AnnotationCooccurrenceExplorer } from "#lib/features/analytics/index.ts";
</script>

<ScrollableBox.Container class="m-1">
	<ScrollableBox.Header>
		<h1>Annotation Co-occurrence</h1>
		<p class="pageSubheading">
			See which published annotations appear together
		</p>
	</ScrollableBox.Header>
	<AnnotationCooccurrenceExplorer />
</ScrollableBox.Container>
