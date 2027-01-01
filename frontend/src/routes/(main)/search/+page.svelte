<script lang="ts">
	import { SearchPage } from "#lib/features/search/index.ts";
</script>

<svelte:head>
	<title>Search | Lang3s</title>
</svelte:head>

<div class="flex min-h-0 flex-1 flex-col gap-4">
	<div class="flex items-center justify-between">
		<h1 class="text-2xl font-bold tracking-tight">Search</h1>
	</div>
	<SearchPage />
</div>
