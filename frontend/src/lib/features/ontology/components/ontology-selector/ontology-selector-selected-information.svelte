<script lang="ts">
	import { cn } from "#lib/utils.ts";
	import type { Snippet } from "svelte";
	import { useOntology } from "./context.svelte.ts";

	let {
		class: className,
		children,
		showPath = true,
		showName = true,
	}: {
		class?: string;
		showPath?: boolean;
		showName?: boolean;
		children?: Snippet;
	} = $props();

	const ctx = useOntology();
</script>

{#if ctx.currentNode == null}
	<div
		class={cn(
			"flex h-full! w-50 gap-1 rounded-lg border bg-muted/50 p-2",
			className,
		)}
	></div>
{:else}
	<div
		class={cn(
			"flex w-50 flex-col gap-2 rounded-lg border bg-muted/50 p-2",
			className,
		)}
	>
		<div
			class={cn(
				"flex w-full flex-col gap-3",
				children && "border-b pb-1",
			)}
		>
			{#if showName}
				<h3 class="truncate border-b pb-1 text-2xl font-bold">
					{ctx.currentNode.name}
				</h3>
			{/if}
			<div class="flex flex-col gap-1">
				{#if showPath}
					<div
						class="flex w-full items-center gap-1 truncate text-sm"
					>
						<h4 class="font-medium">Path</h4>
						<p class="truncate">
							{ctx.currentNode.path.split(".").join(" > ")}
						</p>
					</div>
				{/if}
				<div class="flex w-full items-center gap-1 text-sm">
					<h4 class="font-medium">Description:</h4>
					<p class="truncate">
						{ctx.currentNode.description
							? ctx.currentNode.description
							: "Not defined"}
					</p>
				</div>
			</div>
		</div>
		{@render children?.()}
	</div>
{/if}
