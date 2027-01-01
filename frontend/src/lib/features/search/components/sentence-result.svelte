<script lang="ts">
	import type { SentenceSearchItem } from "#lib/clients/core/types.gen.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import HighlightedText from "#lib/features/search/components/highlighted-text.svelte";
	import { resolve } from "$app/paths";

	let { sentence }: { sentence: SentenceSearchItem } = $props();
</script>

<p>
	<HighlightedText
		text={sentence.text}
		ranges={sentence.ranges}
	/>
</p>
<a
	href={resolve("/(main)/documents/[id]", { id: sentence.document_id })}
	class="link text-sm"
>
	{sanitizeText(sentence.document_title)}
</a>
