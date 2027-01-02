<script lang="ts">
	import type { TextRange } from "#lib/clients/core/types.gen.ts";
	import { documentSentenceQuery } from "#lib/features/common/search-links.ts";
	import HighlightedText from "#lib/features/search/components/highlighted-text.svelte";
	import { resolve } from "$app/paths";

	interface Props {
		documentId: string;
		sentence: { id: string; text: string; ranges: TextRange[] };
	}

	let { documentId, sentence }: Props = $props();
</script>

<!-- Looks like text until hover or focus, because sentences can be long. -->
<a
	href={resolve(
		`/(main)/documents/[id]${documentSentenceQuery(sentence.id)}`,
		{ id: documentId },
	)}
	class="underline-offset-2 hover:text-dodger-blue-700 hover:underline focus-visible:text-dodger-blue-700 focus-visible:underline dark:hover:text-dodger-blue-300 dark:focus-visible:text-dodger-blue-300"
>
	<HighlightedText
		text={sentence.text}
		ranges={sentence.ranges}
	/>
</a>
