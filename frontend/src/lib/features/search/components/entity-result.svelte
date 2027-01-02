<script lang="ts">
	import type { KbEntitySearchItem } from "#lib/clients/core/types.gen.ts";
	import { Badge } from "#lib/components/ui/badge/index.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import AddCriterionButton from "#lib/features/search/components/add-criterion-button.svelte";
	import DocumentCount from "#lib/features/search/components/document-count.svelte";
	import type {
		SearchCriterion,
		SearchState,
	} from "#lib/features/search/schemas.ts";
	import { resolve } from "$app/paths";

	interface Props {
		entity: KbEntitySearchItem;
		search: SearchState;
		onAdd: (criterion: SearchCriterion) => void;
	}

	let { entity, search, onAdd }: Props = $props();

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
	<AddCriterionButton
		criterion={{
			type: "kb_entity",
			kbEntityId: entity.id,
			required: false,
		}}
		name={`${entity.canonical_name} (${entity.ontology_name})`}
		{search}
		{onAdd}
	/>
</div>
{#if otherName !== null}
	<p class="text-sm">Also known as {sanitizeText(otherName)}</p>
{/if}
<DocumentCount count={entity.document_count} />
