<script lang="ts">
	import type { TopicSearchItem } from "#lib/clients/core/types.gen.ts";
	import { documentFilterQuery } from "#lib/features/common/document-filters.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import DocumentCount from "#lib/features/search/components/document-count.svelte";
	import { resolve } from "$app/paths";

	let { topic }: { topic: TopicSearchItem } = $props();

	const query = $derived(documentFilterQuery({ topic: topic.name }));
</script>

<a
	href={resolve(`/(main)/documents${query}`)}
	class="link font-bold"
>
	{sanitizeText(topic.name)}
</a>
<DocumentCount count={topic.document_count} />
