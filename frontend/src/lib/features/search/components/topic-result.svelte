<script lang="ts">
	import type { TopicSearchItem } from "#lib/clients/core/types.gen.ts";
	import { documentFilterQuery } from "#lib/features/common/document-filters.ts";
	import { sanitizeText } from "#lib/features/common/sanitizers.ts";
	import AddCriterionButton from "#lib/features/search/components/add-criterion-button.svelte";
	import DocumentCount from "#lib/features/search/components/document-count.svelte";
	import type {
		SearchCriterion,
		SearchState,
	} from "#lib/features/search/schemas.ts";
	import { resolve } from "$app/paths";

	interface Props {
		topic: TopicSearchItem;
		search: SearchState;
		onAdd: (criterion: SearchCriterion) => void;
	}

	let { topic, search, onAdd }: Props = $props();

	const query = $derived(documentFilterQuery({ topic: topic.name }));
</script>

<div class="flex flex-wrap items-center gap-2">
	<a
		href={resolve(`/(main)/documents${query}`)}
		class="link font-bold"
	>
		{sanitizeText(topic.name)}
	</a>
	<AddCriterionButton
		criterion={{ type: "topic", name: topic.name, required: false }}
		name={topic.name}
		{search}
		{onAdd}
	/>
</div>
<DocumentCount count={topic.document_count} />
