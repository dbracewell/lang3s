<script lang="ts">
	import { Checkbox } from "#lib/components/ui/checkbox/index.ts";
	import { Label } from "#lib/components/ui/label/index.ts";
	import { cn } from "#lib/utils.ts";
	import ChevronRightIcon from "@lucide/svelte/icons/chevron-right";
	import type { Snippet } from "svelte";
	import { useOntology, type Section, type SectionItem } from "./context.ts";
	import {
		areAllSectionChecked,
		isPathChecked,
		isPathDisabled,
		isPathHighlighted,
		isSectionParentChecked,
		toggleEntryChecked,
		toggleSectionChecked,
	} from "./selection.ts";

	let {
		class: className,
		sectionHeader,
		sectionFooter,
		entryAlternativeNextButton,
		entryToolButtons,
		sectionWidth,
	}: {
		class?: string;
		sectionHeader?: Snippet<[Section]>;
		sectionFooter?: Snippet<[Section]>;
		entryToolButtons?: Snippet<[SectionItem]>[] | Snippet<[SectionItem]>;
		entryAlternativeNextButton?: Snippet<[SectionItem]>;
		sectionWidth?: number;
	} = $props();

	const ctx = useOntology();
	let endRef = $state<HTMLDivElement | null>(null);

	$effect(() => {
		// Track current node changes to scroll horizontally to the end
		void ctx.current;
		endRef?.scrollIntoView();
	});

	function toggleSectionAll(section: { path: string }[], checked: boolean) {
		if (!ctx.setCheckedNodes) return;
		ctx.setCheckedNodes((prev) =>
			toggleSectionChecked(prev, section, checked),
		);
	}

	function toggleEntry(o: SectionItem, section: Section, checked: boolean) {
		if (!ctx.setCheckedNodes) return;
		ctx.setCheckedNodes((prev) =>
			toggleEntryChecked(prev, o.path, section, checked),
		);
	}

	let toolButtonSnippets = $derived(
		entryToolButtons == null
			? []
			: Array.isArray(entryToolButtons)
				? entryToolButtons
				: [entryToolButtons],
	);
</script>

<div class="scrollable flex h-full flex-1 flex-col gap-2 overflow-auto">
	<div class="flex w-fit flex-1 gap-1.5">
		{#each ctx.sections as section, i (i)}
			{@const allChecked = areAllSectionChecked(
				section,
				ctx.checkedNodes,
			)}
			{@const parentChecked = isSectionParentChecked(
				section,
				ctx.checkedNodes,
				i,
			)}
			<div class="flex flex-col">
				<div
					class="flex h-full w-50 flex-col rounded border bg-card"
					style:width={sectionWidth ? `${sectionWidth}px` : undefined}
				>
					{#if ctx.setCheckedNodes != null}
						<div
							class={cn(
								"flex items-center gap-2 border-b border-dashed bg-muted px-2 py-1.5",
								allChecked && "bg-heading text-white",
							)}
						>
							<Checkbox
								id={`section-${i}-select-all`}
								checked={allChecked}
								disabled={parentChecked}
								onCheckedChange={(checked) =>
									toggleSectionAll(section, !!checked)}
							/>
							<Label
								for={`section-${i}-select-all`}
								class="text-xs"
							>
								Select All
							</Label>
						</div>
					{/if}
					{@render sectionHeader?.(section)}
					<div class="scrollable h-full overflow-x-auto">
						<div class="w-fit min-w-full">
							{#each section as o (o.name)}
								<div
									class={cn(
										"flex w-full cursor-pointer items-center gap-2 divide-y border-b p-2 text-sm whitespace-nowrap",
										className,
										ctx.breadcrumbs.includes(o.name)
											? " bg-accent!"
											: isPathHighlighted(
														o.path,
														ctx.checkedNodes,
												  )
												? " bg-accent/40!"
												: "hover:bg-accent/20",
									)}
								>
									{#if ctx.setCheckedNodes != null}
										<Checkbox
											class="size-4"
											checked={isPathChecked(
												o.path,
												ctx.checkedNodes,
											)}
											disabled={isPathDisabled(
												o.path,
												ctx.checkedNodes,
												i,
											)}
											onCheckedChange={(checked) =>
												toggleEntry(
													o,
													section,
													!!checked,
												)}
										/>
									{/if}
									<div class="flex flex-1 items-center gap-2">
										<button
											type="button"
											class="flex-1 cursor-pointer text-left focus-visible:underline focus-visible:outline-none"
											aria-current={ctx.breadcrumbs.includes(
												o.name,
											)
												? "true"
												: undefined}
											onclick={() =>
												ctx.setCurrent(o.path)}
										>
											{o.name}
										</button>
										{#each toolButtonSnippets as fn, idx (idx)}
											{@render fn(o)}
										{/each}
										{#if o.hasChildren}
											<!-- Duplicate of the name button for mouse users; skipped by keyboard and screen readers. -->
											<button
												type="button"
												class="cursor-pointer px-1"
												tabindex="-1"
												aria-hidden="true"
												onclick={() =>
													ctx.setCurrent(o.path)}
											>
												<ChevronRightIcon
													class="size-4"
												/>
											</button>
										{:else if entryAlternativeNextButton}
											{@render entryAlternativeNextButton(
												o,
											)}
										{/if}
									</div>
								</div>
							{/each}
						</div>
					</div>
					{@render sectionFooter?.(section)}
				</div>
			</div>
		{/each}
		<div bind:this={endRef}></div>
	</div>
</div>
