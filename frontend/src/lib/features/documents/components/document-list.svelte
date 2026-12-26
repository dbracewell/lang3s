<script lang="ts">
	import type { DocumentInfo } from "#lib/clients/core/types.gen.ts";
	import { Button } from "#lib/components/ui/button/index.ts";
	import { Checkbox } from "#lib/components/ui/checkbox/index.ts";
	import { getUserContext } from "#lib/features/auth/user-context.ts";
	import ReannotateDialog from "#lib/features/documents/components/reannotate-dialog.svelte";
	import { resolve } from "$app/paths";
	import { SvelteSet } from "svelte/reactivity";

	let {
		documents,
		total,
		filtered = false,
	}: {
		documents: readonly DocumentInfo[];
		/** Number of stored documents, used for "Reannotate all". */
		total: number;
		/** Hides "Reannotate all", which reannotates every stored document, not only the listed ones. */
		filtered?: boolean;
	} = $props();

	const user = getUserContext();
	const canReannotate = $derived(user.can("document:reannotate"));

	const selected = new SvelteSet<string>();
	let dialogOpen = $state(false);
	let reannotateAll = $state(false);

	function setSelected(id: string, checked: boolean) {
		if (checked) {
			selected.add(id);
		} else {
			selected.delete(id);
		}
	}

	function openDialog(all: boolean) {
		reannotateAll = all;
		dialogOpen = true;
	}
</script>

{#if canReannotate}
	<div class="sticky top-0 z-10 flex gap-2 bg-background py-1">
		<Button
			type="button"
			variant="outline"
			size="sm"
			disabled={selected.size === 0}
			onclick={() => openDialog(false)}
		>
			Reannotate selected
		</Button>
		{#if !filtered}
			<Button
				type="button"
				variant="outline"
				size="sm"
				disabled={total === 0}
				onclick={() => openDialog(true)}
			>
				Reannotate all
			</Button>
		{/if}
	</div>
	<ReannotateDialog
		bind:open={dialogOpen}
		count={reannotateAll ? total : selected.size}
		documentIds={[...selected]}
		all={reannotateAll}
		onSuccess={() => selected.clear()}
	/>
{/if}
{#each documents as document (document.id)}
	<div class="flex items-start gap-3">
		{#if canReannotate}
			<Checkbox
				class="mt-1"
				aria-label={`Select ${document.title}`}
				bind:checked={
					() => selected.has(document.id),
					(value) => setSelected(document.id, value)
				}
			/>
		{/if}
		<div class="min-w-0 flex-1">
			<a
				href={resolve(`/(main)/documents/[id]`, {
					id: document.id,
				})}
				class="link w-full"
			>
				<div class="font-bold">{document.title}</div>
			</a>
			<div class="text-sm text-muted-foreground">
				{document.snippet}
			</div>
		</div>
	</div>
{/each}
