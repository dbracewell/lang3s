<script lang="ts">
	import { cn } from "#lib/utils.ts";
	import type { Snippet } from "svelte";

	let {
		children,
		class: className,
		orientation = "vertical",
	}: {
		children?: Snippet;
		class?: string;
		orientation?: "horizontal" | "vertical";
	} = $props();
</script>

<div
	class={cn(
		"flex h-full min-h-0 w-full min-w-0 flex-1 justify-between gap-2 overflow-hidden",
		className,
		orientation === "horizontal" ? "flex-row!" : "flex-col!",
	)}
>
	{@render children?.()}
</div>
