<script lang="ts">
	import { Button, buttonVariants } from "#lib/components/ui/button/index.ts";
	import * as Dialog from "#lib/components/ui/dialog/index.ts";
	import { AnnotationColors } from "#lib/features/common/constants.ts";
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
		onSelect: (color: string) => void;
	} = $props();

	let open = $state(false);
	let selectedColor = $derived(defaultColor);
</script>

<Dialog.Root
	bind:open
	onOpenChange={() => {
		selectedColor = defaultColor;
	}}
>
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
			{#each Object.entries(AnnotationColors) as [colorName, colorClass] (colorName)}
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
					<span class={cn("size-4 shrink-0 border", colorClass)}
					></span>
					<span class="truncate">{colorName}</span>
				</button>
			{/each}
		</div>
		<Button
			type="button"
			class="w-full"
			onclick={() => {
				onSelect(selectedColor);
				open = false;
			}}
		>
			Save
		</Button>
	</Dialog.Content>
</Dialog.Root>
