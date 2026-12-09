<script lang="ts">
	import { buttonVariants } from "#lib/components/ui/button/index.ts";
	import * as Command from "#lib/components/ui/command/index.ts";
	import * as Popover from "#lib/components/ui/popover/index.ts";
	import CheckIcon from "@lucide/svelte/icons/check";
	import ChevronRightIcon from "@lucide/svelte/icons/chevron-right";
	import NetworkIcon from "@lucide/svelte/icons/network";
	import { useOntology } from "./context.ts";
	import { isPathChecked, isStrictDescendant } from "./selection.ts";

	let { maxBreadcrumbs = 4 }: { maxBreadcrumbs?: number } = $props();

	const ctx = useOntology();
	let searchOpen = $state(false);

	let searchableNodes = $derived(
		Object.values(ctx.ontology?.nodes ?? {}).filter((o) =>
			isStrictDescendant(o.path, ctx.rootNode),
		),
	);
</script>

<div
	class="scrollable flex w-full min-w-full shrink-0 items-center gap-2 overflow-x-auto rounded border bg-muted p-2 text-xs text-muted-foreground"
>
	<Popover.Root bind:open={searchOpen}>
		<Popover.Trigger
			class={buttonVariants({ variant: "outline", size: "icon-xs" })}
			role="combobox"
			aria-expanded={searchOpen}
			aria-label="Search ontology concepts"
		>
			<NetworkIcon />
		</Popover.Trigger>
		<Popover.Content
			class="w-50 p-0 sm:w-125"
			align="start"
		>
			<Command.Root>
				<Command.Input placeholder="Search for concept..." />
				<Command.List class="w-full">
					<Command.Empty>Nothing found.</Command.Empty>
					<Command.Group>
						{#each searchableNodes as o (o.path)}
							<Command.Item
								value={o.path}
								class="flex items-center justify-between gap-2"
								onSelect={() => {
									ctx.setCurrent(o.path);
									searchOpen = false;
								}}
							>
								<div class="flex-1 truncate">
									{o.path.split(".").slice(1).join(" > ")}
								</div>
								{#if isPathChecked(o.path, ctx.checkedNodes)}
									<CheckIcon />
								{/if}
							</Command.Item>
						{/each}
					</Command.Group>
				</Command.List>
			</Command.Root>
		</Popover.Content>
	</Popover.Root>

	{#each ctx.breadcrumbs as value, index (index)}
		{@const length = ctx.breadcrumbs.length}
		{#if index + 1 === length}
			<span>{value}</span>
		{:else if length >= maxBreadcrumbs && index === 1}
			... <ChevronRightIcon class="size-3" />
		{:else if length >= maxBreadcrumbs && index > length - 2}
			<!-- collapsed crumb -->
		{:else}
			<button
				type="button"
				class="link"
				onclick={() =>
					ctx.setCurrent(
						ctx.breadcrumbs.slice(0, index + 1).join("."),
					)}
			>
				{value}
			</button>
			{#if index + 1 < length}
				<ChevronRightIcon class="size-3" />
			{/if}
		{/if}
	{/each}
</div>
