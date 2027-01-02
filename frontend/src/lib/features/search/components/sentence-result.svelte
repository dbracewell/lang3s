<script lang="ts">
	import type { SentenceSearchItem } from "#lib/clients/core/types.gen.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import SentenceLink from "#lib/features/search/components/sentence-link.svelte";
	import { resolve } from "$app/paths";

	let { sentence }: { sentence: SentenceSearchItem } = $props();
</script>

<p>
	<SentenceLink
		documentId={sentence.document_id}
		{sentence}
	/>
</p>
<a
	href={resolve("/(main)/documents/[id]", { id: sentence.document_id })}
	class="link text-sm"
>
	{sanitizeText(sentence.document_title)}
</a>
