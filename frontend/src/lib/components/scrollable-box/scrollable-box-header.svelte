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
	data-slot="scrollable-box-header"
	class={cn("mb-4 flex w-full flex-col gap-1", className)}
	{...restProps}
>
	{@render children?.()}
</div>
