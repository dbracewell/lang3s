<script lang="ts">
	type HelpTooltipProps = {
		label?: string;
		children?: Snippet;
		class?: string;
	};
	import * as Popover from "#lib/components/ui/popover/index.ts";
	import CircleQuestionMark from "@lucide/svelte/icons/circle-question-mark";
	import { cn } from "#lib/utils.ts";
	import type { Snippet } from "svelte";

	let {
		children,
		class: className,
		label = "More Information",
	}: HelpTooltipProps = $props();
</script>

<Popover.Root>
	<Popover.Trigger>
		<CircleQuestionMark
			aria-label={label}
			class={cn("size-4 cursor-pointer text-muted-foreground", className)}
		/>
	</Popover.Trigger>
	<Popover.Content
		class="z-50 w-80 rounded-lg border bg-popover p-4 text-popover-foreground shadow-lg"
		side="top"
		sideOffset={5}
	>
		{@render children?.()}
	</Popover.Content>
</Popover.Root>
