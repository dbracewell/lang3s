<script lang="ts">
	import { CorpusOverview } from "#lib/features/overview/index.ts";
</script>

<svelte:head>
	<title>Corpus overview | Lang3s</title>
</svelte:head>

<!-- Fills the layout's padding, so the scrollbar sits at the edge and focus rings are not clipped. -->
<div class="scrollable relative -m-4 flex flex-1 flex-col p-4">
	<CorpusOverview />
</div>
