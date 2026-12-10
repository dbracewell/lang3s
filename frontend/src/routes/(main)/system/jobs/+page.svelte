<script lang="ts">
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import { JobTable } from "#lib/features/jobs/index.ts";
</script>

<ScrollableBox.Container>
	<ScrollableBox.Header>
		<h1>Jobs</h1>
		<p class="pageSubheading">View and manage jobs.</p>
	</ScrollableBox.Header>
	<JobTable />
</ScrollableBox.Container>
