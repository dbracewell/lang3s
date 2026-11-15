<script lang="ts">
	import { useOntology } from "./context.svelte.ts";

	const ctx = useOntology();

	let selectedCount = $derived(
		Object.values(ctx.ontology?.nodes ?? {}).filter((o) =>
			ctx.checkedNodes.some((c) => o.path.startsWith(c)),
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
