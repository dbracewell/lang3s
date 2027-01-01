<script lang="ts">
	import type { TextRange } from "#lib/clients/core/types.gen.ts";
	import { splitByRanges } from "#lib/features/search/highlight.ts";

	let { text, ranges }: { text: string; ranges: TextRange[] } = $props();

	const parts = $derived(splitByRanges(text, ranges));
</script>

{#each parts as part, index (index)}
	{#if part.highlighted}
		<mark class="rounded-xs bg-yellow-200 text-black">{part.text}</mark>
	{:else}
		{part.text}
	{/if}
{/each}
