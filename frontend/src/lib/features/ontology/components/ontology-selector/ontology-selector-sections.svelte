<script lang="ts">
	import { Checkbox } from "#lib/components/ui/checkbox/index.ts";
	import { Label } from "#lib/components/ui/label/index.ts";
	import { cn } from "#lib/utils.ts";
	import ChevronRightIcon from "@lucide/svelte/icons/chevron-right";
	import type { Snippet } from "svelte";
	import { useOntology, type Section, type SectionItem } from "./context.ts";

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

	function isSelected(path: string, checkedNodes?: string[]) {
		if (checkedNodes == null || checkedNodes.length === 0) {
			return false;
		}
		return checkedNodes.some(
			(p) => path.startsWith(p) || p.startsWith(path),
		);
	}

	function isSectionParentChecked(section: { path: string }[]) {
		return section.some((o) =>
			ctx.checkedNodes.some((p) => o.path.startsWith(p) && o.path !== p),
		);
	}

	function areAllSectionChecked(section: { path: string }[]) {
		return (
			section.length > 0 &&
			section.every((o) =>
				ctx.checkedNodes.some((p) => o.path.startsWith(p)),
			)
		);
	}

	function toggleSectionAll(section: { path: string }[], checked: boolean) {
		if (!ctx.setCheckedNodes) return;
		if (checked) {
			ctx.setCheckedNodes((prev) => {
				const toKeep = prev.filter(
					(p) => !section.some((o) => p.startsWith(o.path)),
				);
				return [...toKeep, ...section.map((o) => o.path)];
			});
		} else {
			ctx.setCheckedNodes((prev) =>
				prev.filter((n) => !section.some((p) => p.path === n)),
			);
		}
	}

	function toggleEntry(o: SectionItem, checked: boolean) {
		if (!ctx.setCheckedNodes) return;
		if (checked) {
			ctx.setCheckedNodes((prev) =>
				prev.some((p) => o.path.startsWith(p))
					? prev
					: [...prev.filter((p) => !p.startsWith(o.path)), o.path],
			);
		} else {
			ctx.setCheckedNodes((prev) => prev.filter((n) => n !== o.path));
		}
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
			{@const allChecked = areAllSectionChecked(section)}
			{@const parentChecked = isSectionParentChecked(section)}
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
											: isSelected(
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
											checked={ctx.checkedNodes.some(
												(p) => o.path.startsWith(p),
											)}
											disabled={ctx.checkedNodes.some(
												(p) =>
													o.path.startsWith(p) &&
													o.path !== p,
											)}
											onCheckedChange={(checked) =>
												toggleEntry(o, !!checked)}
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
