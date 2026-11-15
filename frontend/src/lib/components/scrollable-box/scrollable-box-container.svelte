<script lang="ts">
	import { cn } from "#lib/utils.js";
	import type { HTMLAttributes } from "svelte/elements";

	let {
		class: className,
		children,
		...restProps
	}: HTMLAttributes<HTMLDivElement> = $props();
</script>

<div
	data-slot="scrollable-box-container"
	class={cn("flex min-h-0 flex-1 flex-col", className)}
	{...restProps}
>
	{@render children?.()}
</div>
