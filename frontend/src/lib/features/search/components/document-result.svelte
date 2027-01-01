<script lang="ts">
	import type { DocumentSearchItem } from "#lib/clients/core/types.gen.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import HighlightedText from "#lib/features/search/components/highlighted-text.svelte";
	import { resolve } from "$app/paths";

	let { document }: { document: DocumentSearchItem } = $props();
</script>

<a
	href={resolve("/(main)/documents/[id]", { id: document.id })}
	class="link font-bold"
>
	{sanitizeText(document.title)}
</a>
{#each document.sentences as sentence (sentence.id)}
	<p class="text-sm">
		<HighlightedText
			text={sentence.text}
			ranges={sentence.ranges}
		/>
	</p>
{/each}
