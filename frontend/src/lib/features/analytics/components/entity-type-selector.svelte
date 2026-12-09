<script lang="ts">
	import { OntologySelectorDialog } from "#lib/components/ontology-selector/index.ts";
	import Button from "#lib/components/ui/button/button.svelte";
	import ChevronRight from "@lucide/svelte/icons/chevron-right";

	type EntityTypeSelectProps = {
		nodes: string[];
		onSelect: (selectedNodes: string[]) => void;
	};

	const { nodes, onSelect }: EntityTypeSelectProps = $props();

	let open = $state(false);
</script>

<div class="relative flex flex-col">
	<Button
		onclick={() => {
			open = !open;
		}}
		variant="outline"
		class="m-0! h-9 px-0!  has-data-[icon=inline-end]:pr-0! has-data-[icon=inline-start]:pl-0!"
		size="lg"
	>
		{#if open}
			<ChevronRight class="rotate-90" />
		{:else}
			<ChevronRight />
		{/if} Type</Button
	>
	{#if open}
		<div
			class="absolute top-9 left-1/2 z-10 flex h-50 w-60 -translate-x-1/2 flex-col gap-1 border bg-popover"
		>
			<div class="flex flex-1 flex-col gap-1 overflow-y-auto">
				<h3 class="bg-muted p-1 text-sm text-muted-foreground">
					Selected Entity Types
				</h3>
				{#each nodes as node (node)}
					<div class="truncate px-2 text-xs even:bg-alternate-row">
						{node.split(".").at(-1)}
					</div>
				{/each}
			</div>
			<div class="flex flex-col border-t p-2">
				<OntologySelectorDialog
					rootNode="ALL.Entity"
					defaultCheckedNodes={nodes}
					{onSelect}
				>
					{#snippet trigger()}
						<span>Select...</span>
					{/snippet}
				</OntologySelectorDialog>
			</div>
		</div>
	{/if}
</div>
