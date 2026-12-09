<script lang="ts">
	import { useOntology } from "./context.ts";
	import { isPathChecked } from "./selection.ts";

	const ctx = useOntology();

	let selectedCount = $derived(
		Object.values(ctx.ontology?.nodes ?? {}).filter((o) =>
			isPathChecked(o.path, ctx.checkedNodes),
		).length,
	);
</script>

{#if ctx.checkedNodes.length > 0}
	<div
		class="rounded border border-dashed bg-accent p-1 text-xs text-accent-foreground"
	>
		{selectedCount} Selected
	</div>
{/if}
