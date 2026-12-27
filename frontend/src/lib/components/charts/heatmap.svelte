<script
	lang="ts"
	module
>
	/** Cells without a value have no `cell`. */
	type Position = {
		row: HeatmapAxisItem;
		column: HeatmapAxisItem;
		cell?: HeatmapCell;
	};

	const ARROWS: Partial<Record<string, [rows: number, columns: number]>> = {
		ArrowUp: [-1, 0],
		ArrowDown: [1, 0],
		ArrowLeft: [0, -1],
		ArrowRight: [0, 1],
	};
</script>

<script lang="ts">
	import { Tooltip as TooltipPrimitive } from "bits-ui";
	import * as Tooltip from "#lib/components/ui/tooltip/index.ts";
	import {
		heatmapScale,
		type HeatmapAxisItem,
		type HeatmapCell,
	} from "#lib/components/charts/heatmap.ts";
	import { cn } from "#lib/utils.ts";

	type Props = {
		rows: HeatmapAxisItem[];
		columns: HeatmapAxisItem[];
		/** At most one per row and column. */
		cells: HeatmapCell[];
		/** Accessible name of the table. */
		label: string;
		/** What a row and column without a cell mean, such as "No sales". */
		emptyLabel: string;
	};

	let { rows, columns, cells, label, emptyLabel }: Props = $props();

	const key = (row: string, column: string) => JSON.stringify([row, column]);
	const cellsByKey = $derived(
		new Map(cells.map((cell) => [key(cell.row, cell.column), cell])),
	);
	const scale = $derived(heatmapScale(cells.map(({ value }) => value)));

	/**
	 * The cube root spreads out the low values, because a few high ones are common. The lowest value
	 * still gets some colour.
	 */
	function shadeColor(shade: number): string {
		const percent = 15 + 85 * Math.cbrt(shade);
		return `color-mix(in oklab, var(--chart-1) ${percent}%, var(--card))`;
	}
	const legendColors = [0, 0.01, 0.05, 0.15, 0.4, 1]
		.map((shade) => `${shadeColor(shade)} ${shade * 100}%`)
		.join(", ");

	// The only cell in the Tab order. The axes may have become shorter since it was focused.
	let focused = $state({ row: 0, column: 0 });
	const tabStop = $derived({
		row: Math.min(focused.row, rows.length - 1),
		column: Math.min(focused.column, columns.length - 1),
	});

	let body = $state<HTMLTableSectionElement>();

	function moveFocus(event: KeyboardEvent, row: number, column: number) {
		const step = ARROWS[event.key];
		// With a modifier, the arrow keys belong to the browser, such as Alt+Left for Back.
		if (
			!step ||
			event.altKey ||
			event.ctrlKey ||
			event.metaKey ||
			event.shiftKey
		)
			return;
		event.preventDefault();
		body?.rows[row + step[0]]
			// The first cell is the row header.
			?.querySelectorAll<HTMLElement>("td > *")
			[column + step[1]]?.focus();
	}

	/** Focus alone can leave a cell under the row headers. A click must not move the grid, though. */
	function revealFocus(control: HTMLElement) {
		if (!control.matches(":focus-visible")) return;
		control.scrollIntoView({ block: "nearest", inline: "nearest" });
	}

	// All cells share one tooltip, which keeps a large grid fast.
	const tether = TooltipPrimitive.createTether<Position>();

	// The tooltip itself ignores touch, so a tap opens it here. The pointerdown closes an open one,
	// so a second tap on the same cell must not open it again.
	let opensOnTap = false;

	const valueText = (cell?: HeatmapCell) =>
		cell ? cell.value.toLocaleString() : emptyLabel;

	// The focus ring has two colours, so that one of them stands out against any shade. It is inside
	// the cell, where neither the row headers nor the edge of the grid can hide it.
	const cellClass =
		"flex h-8 w-full items-center justify-center rounded-xs outline-none focus-visible:inset-ring-4 focus-visible:inset-ring-background focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-foreground focus-visible:outline-solid";
</script>

{#snippet missingMark()}
	<span class="size-1 rounded-full bg-muted-foreground"></span>
{/snippet}

<div class="flex flex-col gap-3">
	<!-- Not a Tab stop of its own, which Firefox makes of anything that scrolls. -->
	<div
		class="relative isolate w-full overflow-x-auto"
		style:--row-header-width="clamp(7rem, 22cqw, 14rem)"
		style:scroll-padding-left="var(--row-header-width)"
		tabindex="-1"
	>
		<Tooltip.Provider>
			<table
				aria-label={label}
				class="w-full table-fixed border-separate border-spacing-0 text-xs"
				style:min-width="calc(var(--row-header-width) + {columns.length} *
				2.25rem)"
			>
				<thead>
					<tr>
						<td
							class="sticky left-0 z-10 bg-card"
							style:width="var(--row-header-width)"
						></td>
						{#each columns as column (column.id)}
							<th
								scope="col"
								class="px-0 pb-1.5 align-bottom font-medium"
							>
								<span
									class="inline-block max-h-32 max-w-full rotate-180 truncate [writing-mode:vertical-rl]"
								>
									{column.label}
								</span>
							</th>
						{/each}
					</tr>
				</thead>
				<tbody bind:this={body}>
					{#each rows as row, rowIndex (row.id)}
						<tr>
							<th
								scope="row"
								class="sticky left-0 z-10 bg-card p-0 text-left font-medium"
							>
								<span
									class="flex h-8 items-center overflow-hidden pr-2"
								>
									<span
										class="line-clamp-2 min-w-0 wrap-anywhere"
									>
										{row.label}
									</span>
								</span>
							</th>
							{#each columns as column, columnIndex (column.id)}
								{@const cell = cellsByKey.get(
									key(row.id, column.id),
								)}
								{@const name = `${row.label}, ${column.label}, ${valueText(cell)}`}
								<td class="p-px">
									<Tooltip.Trigger
										{tether}
										payload={{ row, column, cell }}
										data-slot="heatmap-cell"
										data-missing={!cell}
										class={cn(
											cellClass,
											!cell?.href && "cursor-default",
										)}
										style={cell &&
											`background-color: ${shadeColor(scale.shade(cell.value))}`}
										tabindex={rowIndex === tabStop.row &&
										columnIndex === tabStop.column
											? 0
											: -1}
										onfocus={({ currentTarget }) => {
											focused = {
												row: rowIndex,
												column: columnIndex,
											};
											revealFocus(currentTarget);
										}}
										onkeydown={(event) =>
											moveFocus(
												event,
												rowIndex,
												columnIndex,
											)}
										onpointerdown={({
											pointerType,
											currentTarget,
										}) => {
											opensOnTap =
												pointerType === "touch" &&
												!cell?.href &&
												currentTarget.dataset.state ===
													"closed";
										}}
										onclick={(event) => {
											// A click from the keyboard has no detail.
											if (
												!opensOnTap ||
												event.detail === 0
											)
												return;
											// Keeps the tooltip's own click handler from closing it.
											event.preventDefault();
											tether.open(event.currentTarget.id);
										}}
									>
										{#snippet child({ props })}
											{#if cell?.href}
												<!-- eslint-disable svelte/no-navigation-without-resolve -- callers resolve the href -->
												<a
													{...props}
													type={undefined}
													href={cell.href}
													aria-label={name}
												></a>
												<!-- eslint-enable svelte/no-navigation-without-resolve -->
											{:else}
												<button
													{...props}
													type="button"
													aria-label={name}
												>
													{#if !cell}
														{@render missingMark()}
													{/if}
												</button>
											{/if}
										{/snippet}
									</Tooltip.Trigger>
								</td>
							{/each}
						</tr>
					{/each}
				</tbody>
			</table>

			<!-- Not hoverable, because it would keep the pointer from the cells that it covers. -->
			<Tooltip.Root
				{tether}
				disableHoverableContent
			>
				{#snippet children({ payload })}
					<Tooltip.Content class="max-w-[min(20rem,90vw)]">
						{#if payload}
							<div class="flex min-w-0 flex-col wrap-anywhere">
								<span class="font-medium">
									{payload.row.label}
								</span>
								<span>{payload.column.label}</span>
								<span class="tabular-nums">
									{valueText(payload.cell)}
								</span>
							</div>
						{/if}
					</Tooltip.Content>
				{/snippet}
			</Tooltip.Root>
		</Tooltip.Provider>
	</div>

	<div
		data-slot="heatmap-legend"
		class="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground"
	>
		{#if cells.length > 0}
			<span class="flex items-center gap-1.5 tabular-nums">
				<span class="sr-only">Lowest</span>
				{scale.min.toLocaleString()}
				<span
					class="h-3 w-24 rounded-xs"
					style:background={scale.min === scale.max
						? shadeColor(1)
						: `linear-gradient(to right, ${legendColors})`}
				></span>
				<span class="sr-only">Highest</span>
				{scale.max.toLocaleString()}
			</span>
		{/if}
		<span class="flex items-center gap-1.5">
			{@render missingMark()}
			{emptyLabel}
		</span>
	</div>
</div>
