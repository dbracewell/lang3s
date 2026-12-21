<script lang="ts">
	import * as ScrollableBox from "#lib/components/scrollable-box/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	import { AnnotateDialog, JobTable } from "#lib/features/jobs/index.ts";
	import UploadIcon from "@lucide/svelte/icons/upload";

	const user = getUserContext();
	const canAnnotate = $derived(user.can("job:create"));

	let annotateOpen = $state(false);
</script>

<ScrollableBox.Container>
	<ScrollableBox.Header>
		<div class="flex items-start justify-between gap-4">
			<div class="flex flex-col gap-1">
				<h1>Jobs</h1>
				<p class="pageSubheading">View and manage jobs.</p>
			</div>
			{#if canAnnotate}
				<Button
					variant="listButton"
					onclick={() => (annotateOpen = true)}
				>
					<UploadIcon /> Annotate
				</Button>
			{/if}
		</div>
	</ScrollableBox.Header>
	<JobTable />
</ScrollableBox.Container>
{#if canAnnotate}
	<AnnotateDialog bind:open={annotateOpen} />
{/if}
