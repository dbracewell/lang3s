<script lang="ts">
	import { KbExplorer } from "#lib/features/kb/index.ts";
</script>

<svelte:head>
	<title>Knowledge Base | Lang3s</title>
</svelte:head>

<div class="flex min-h-0 flex-1 flex-col gap-4">
	<div class="flex items-center justify-between">
		<h1 class="text-2xl font-bold tracking-tight">Knowledge Base</h1>
	</div>
	<KbExplorer />
</div>
