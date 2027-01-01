<script lang="ts">
	import type { KbEntitySearchItem } from "#lib/clients/core/types.gen.ts";
	import { Badge } from "#lib/components/ui/badge/index.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import DocumentCount from "#lib/features/search/components/document-count.svelte";
	import { resolve } from "$app/paths";

	let { entity }: { entity: KbEntitySearchItem } = $props();

	const otherName = $derived(
		entity.matched_name === entity.canonical_name
			? null
			: entity.matched_name,
	);
</script>

<div class="flex flex-wrap items-center gap-2">
	<a
		href={resolve("/(main)/kb/[id]", { id: String(entity.id) })}
		class="link font-bold"
	>
		{sanitizeText(entity.canonical_name)}
	</a>
	<Badge variant="outline">{sanitizeText(entity.ontology_name)}</Badge>
</div>
{#if otherName !== null}
	<p class="text-sm">Also known as {sanitizeText(otherName)}</p>
{/if}
<DocumentCount count={entity.document_count} />
