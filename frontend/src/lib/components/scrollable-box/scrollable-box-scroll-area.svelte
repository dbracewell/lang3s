<script lang="ts">
	import { cn } from "#lib/utils.js";
	import type { HTMLAttributes } from "svelte/elements";

	let {
		class: className,
		outerClass,
		children,
		...restProps
	}: HTMLAttributes<HTMLDivElement> & {
		outerClass?: string;
	} = $props();
</script>

<div
	data-slot="scrollable-box-scroll-area"
	class={cn(
		"scrollable flex-1 overscroll-contain rounded-lg border p-2 [scrollbar-gutter:stable]",
		outerClass,
	)}
	{...restProps}
>
	<div class={cn("flex flex-col", className)}>
		{@render children?.()}
	</div>
</div>
