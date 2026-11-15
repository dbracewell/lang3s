<script lang="ts">
	import { cn } from "#lib/utils.ts";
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
		"scrollable flex-1 [scrollbar-gutter:stable] overscroll-contain rounded-lg border p-2",
		outerClass,
	)}
	{...restProps}
>
	<div class={cn("flex flex-col", className)}>
		{@render children?.()}
	</div>
</div>
