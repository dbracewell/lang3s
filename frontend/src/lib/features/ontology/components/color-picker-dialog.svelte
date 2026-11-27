<script lang="ts">
	import { Button, buttonVariants } from "#lib/components/ui/button/index.ts";
	import * as Dialog from "#lib/components/ui/dialog/index.ts";
	import {
		AnnotationColors,
		CONCEPT_COLORS,
	} from "#lib/features/common/constants.ts";
	import { cn } from "#lib/utils.ts";
	import PaletteIcon from "@lucide/svelte/icons/palette";
	import type { Snippet } from "svelte";

	let {
		title,
		defaultColor = "",
		onSelect,
	}: {
		title: string | Snippet;
		defaultColor?: string;
		onSelect: (color: string) => void | Promise<void>;
	} = $props();

	let open = $state(false);
	let saving = $state(false);
	let selectedColor = $derived(defaultColor);

	/** Ignores close requests (Escape, the Close button, outside clicks) while a save is pending. */
	function setOpen(value: boolean) {
		if (saving) return;
		selectedColor = defaultColor;
		open = value;
	}

	async function save() {
		if (saving) return;
		saving = true;
		try {
			await onSelect(selectedColor);
		} catch {
			// The caller reports the failure; stay open with the picked color.
			return;
		} finally {
			saving = false;
		}
		open = false;
	}
</script>

<Dialog.Root bind:open={() => open, setOpen}>
	<Dialog.Trigger
		class={buttonVariants({ variant: "ghost", size: "icon-xs" })}
		aria-label="Choose visualization color"
	>
		<PaletteIcon />
	</Dialog.Trigger>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>
				{#if typeof title === "string"}
					{title}
				{:else}
					{@render title()}
				{/if}
			</Dialog.Title>
			<Dialog.Description class="sr-only">
				Select a visualization color.
			</Dialog.Description>
		</Dialog.Header>
		<div class="grid grid-cols-3 gap-2 py-2 sm:grid-cols-4">
			{#each CONCEPT_COLORS as colorName (colorName)}
				<button
					type="button"
					class={cn(
						"flex items-center gap-2 rounded-md border p-2 text-xs transition-colors hover:bg-accent",
						selectedColor === colorName &&
							"border-primary ring-2 ring-ring/50",
					)}
					onclick={() => {
						selectedColor = colorName;
					}}
				>
					<span
						class={cn(
							"size-4 shrink-0 border",
							AnnotationColors[colorName],
						)}
					></span>
					<span class="truncate">{colorName}</span>
				</button>
			{/each}
		</div>
		<Button
			type="button"
			class="w-full"
			disabled={saving}
			onclick={save}
		>
			Save
		</Button>
	</Dialog.Content>
</Dialog.Root>
