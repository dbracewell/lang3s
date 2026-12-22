<script lang="ts">
	import { OntologySelectorDialog } from "#lib/components/ontology-selector/index.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { ONTOLOGY_ENTITY_ROOT } from "#lib/features/common/constants.ts";
	import FilterIcon from "@lucide/svelte/icons/filter";

	interface Props {
		nodes: string[];
		onSelect: (selectedNodes: string[]) => void;
	}

	let { nodes, onSelect }: Props = $props();
</script>

<div class="flex items-center gap-2">
	<OntologySelectorDialog
		rootNode={ONTOLOGY_ENTITY_ROOT}
		defaultCheckedNodes={nodes}
		{onSelect}
		size="sm"
		variant="outline"
	>
		{#snippet trigger()}
			<FilterIcon data-icon="inline-start" />
			{#if nodes.length > 0}
				Types ({nodes.length})
			{:else}
				Filter by type
			{/if}
		{/snippet}
	</OntologySelectorDialog>
	{#if nodes.length > 0}
		<Button
			variant="ghost"
			size="sm"
			type="button"
			onclick={() => onSelect([])}
		>
			Clear types
		</Button>
	{/if}
</div>
