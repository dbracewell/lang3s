<script lang="ts">
	import * as Tooltip from "#lib/components/ui/tooltip/index.ts";
	import {
		treemapCells,
		type TreemapCell,
		type TreemapNode,
	} from "#lib/components/charts/treemap.ts";
	import { cn } from "#lib/utils.ts";

	type Props = {
		nodes: TreemapNode[];
		/** Accessible name of the list of cells. */
		label: string;
	};

	let { nodes, label }: Props = $props();

	let width = $state(0);
	let height = $state(0);
	const cells = $derived(treemapCells(nodes, width, height));

	// By cell id. Hidden labels keep their size, so they come back once they fit.
	const labelWidths = $state<Record<string, number>>({});
	const labelHeights = $state<Record<string, number>>({});

	// The tooltip itself ignores touch, so a tap opens it here. The pointerdown closes an open one,
	// so a second tap on the same cell must not open it again.
	let opensOnTap = false;

	/**
	 * Black on a cell with a relative luminance above 0.179, where black and white contrast equally,
	 * and white on others. The browser computes it, so it follows CSS variables and dark mode.
	 */
	const channel =
		"clamp(0, (0.179 - (0.2126 * r + 0.7152 * g + 0.0722 * b)) * 100000, 1)";
	const labelColor = `color(from var(--cell-color) srgb-linear ${channel} ${channel} ${channel})`;

	/**
	 * Svelte's `style:` directive can write its values into the style attribute unescaped, where a
	 * semicolon would start another declaration. No CSS colour contains one.
	 */
	function cellColor({ color }: TreemapCell): string {
		return color && !color.includes(";") ? color : "var(--chart-1)";
	}

	// The lines between cells are inset shadows, which don't change the size of a cell. The focus
	// ring has two colours, so that one of them stands out against any cell.
	const cellClass =
		"relative flex size-full overflow-hidden inset-shadow-[-1px_-1px_0_var(--card)] outline-none focus-visible:ring-2 focus-visible:ring-background focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground focus-visible:outline-solid";
</script>

{#snippet cellText(cell: TreemapCell)}
	<span
		data-slot="treemap-label"
		class={cn(
			"absolute px-1.5 py-1 text-xs font-medium whitespace-nowrap",
			!(
				labelWidths[cell.id] <= cell.width &&
				labelHeights[cell.id] <= cell.height
			) && "invisible",
		)}
		bind:offsetWidth={labelWidths[cell.id]}
		bind:offsetHeight={labelHeights[cell.id]}
	>
		{cell.label}
	</span>
{/snippet}

<Tooltip.Provider>
	<!-- Safari drops list semantics from unstyled lists without an explicit role. -->
	<ul
		role="list"
		aria-label={label}
		class="relative isolate h-80 w-full"
		bind:clientWidth={width}
		bind:clientHeight={height}
	>
		{#each cells as cell (cell.id)}
			{let open = $state(false)}
			{@const name = `${cell.label}, ${cell.value.toLocaleString()}`}
			<!-- The colour comes last, so that an unclosed bracket in it can't swallow other styles. -->
			<li
				data-slot="treemap-cell"
				class="absolute has-focus-visible:z-10"
				style:left="{cell.x}px"
				style:top="{cell.y}px"
				style:width="{cell.width}px"
				style:height="{cell.height}px"
				style:background-color="var(--cell-color)"
				style:color={labelColor}
				style:--cell-color={cellColor(cell)}
			>
				<Tooltip.Root bind:open>
					<Tooltip.Trigger
						class={cn(cellClass, !cell.href && "cursor-default")}
						onpointerdown={({ pointerType }) => {
							opensOnTap =
								pointerType === "touch" && !cell.href && !open;
						}}
						onclick={(event) => {
							// A click from the keyboard has no detail.
							if (!opensOnTap || event.detail === 0) return;
							// Keeps the tooltip's own click handler from closing it.
							event.preventDefault();
							open = true;
						}}
					>
						{#snippet child({ props })}
							{#if cell.href}
								<!-- eslint-disable svelte/no-navigation-without-resolve -- callers resolve the href -->
								<a
									{...props}
									type={undefined}
									href={cell.href}
									aria-label={name}
								>
									{@render cellText(cell)}
								</a>
								<!-- eslint-enable svelte/no-navigation-without-resolve -->
							{:else}
								<button
									{...props}
									type="button"
									aria-label={name}
								>
									{@render cellText(cell)}
								</button>
							{/if}
						{/snippet}
					</Tooltip.Trigger>
					<Tooltip.Content class="max-w-[min(20rem,90vw)]">
						<div class="flex min-w-0 flex-col wrap-anywhere">
							<span class="font-medium">{cell.label}</span>
							<span class="tabular-nums">
								{cell.value.toLocaleString()}
							</span>
							{#if cell.parents.length > 0}
								<span>{cell.parents.join(" › ")}</span>
							{/if}
						</div>
					</Tooltip.Content>
				</Tooltip.Root>
			</li>
		{/each}
	</ul>
</Tooltip.Provider>
