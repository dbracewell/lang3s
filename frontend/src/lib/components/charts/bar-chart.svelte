<script lang="ts">
	import { Bar, BarChart } from "layerchart";
	import * as Tooltip from "#lib/components/ui/tooltip/index.ts";
	import {
		barColors,
		legendEntries,
		type BarChartItem,
	} from "#lib/components/charts/bar-chart.ts";
	import { cn } from "#lib/utils.ts";

	type Props = {
		items: BarChartItem[];
		/** Accessible name of the list of rows. */
		label: string;
	};

	let { items, label }: Props = $props();

	// Rows grow with the root font size. The chart needs pixels, so it follows the measured list.
	let listHeight = $state(0);
	const rowHeight = $derived(
		items.length > 0 ? listHeight / items.length : 0,
	);
	// Leaves a thin bar under the row's text.
	const barInsets = $derived({
		top: (rowHeight * 30) / 44,
		bottom: (rowHeight * 6) / 44,
	});

	const colors = $derived(barColors(items));
	const legend = $derived(legendEntries(items));
	const max = $derived(Math.max(0, ...items.map((item) => item.value)));

	// Flex, because a block button centres its content vertically and a link does not.
	const rowClass =
		"flex size-full items-start rounded-md px-2 pt-1.5 text-left outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring";
</script>

{#snippet rowText(item: BarChartItem)}
	<span class="flex min-w-0 flex-1 items-baseline gap-3 text-sm">
		<span class="min-w-0 flex-1 truncate">{item.label}</span>
		<span class="shrink-0 font-medium tabular-nums">
			{item.value.toLocaleString()}
		</span>
	</span>
{/snippet}

<div class="flex flex-col gap-3">
	<div class="relative">
		<Tooltip.Provider>
			<!-- Safari drops list semantics from unstyled lists without an explicit role. -->
			<ul
				role="list"
				aria-label={label}
				bind:clientHeight={listHeight}
			>
				{#each items as item (item.id)}
					<li style:height="2.75rem">
						<Tooltip.Root>
							<Tooltip.Trigger
								class={cn(
									rowClass,
									!item.href && "cursor-default",
								)}
							>
								{#snippet child({ props })}
									{#if item.href}
										<!-- eslint-disable svelte/no-navigation-without-resolve -- callers resolve the href -->
										<a
											{...props}
											type={undefined}
											href={item.href}
										>
											{@render rowText(item)}
										</a>
										<!-- eslint-enable svelte/no-navigation-without-resolve -->
									{:else}
										<button
											{...props}
											type="button"
										>
											{@render rowText(item)}
										</button>
									{/if}
								{/snippet}
							</Tooltip.Trigger>
							<Tooltip.Content class="max-w-[min(20rem,90vw)]">
								<div
									class="flex min-w-0 flex-col wrap-anywhere"
								>
									<span class="font-medium">{item.label}</span
									>
									<span class="tabular-nums">
										{item.value.toLocaleString()}
									</span>
									{#if item.group}
										<span>{item.group}</span>
									{/if}
								</div>
							</Tooltip.Content>
						</Tooltip.Root>
					</li>
				{/each}
			</ul>
		</Tooltip.Provider>

		<!-- Drawn over the rows so their hover background does not hide the bars. -->
		{#if rowHeight > 0}
			<div
				aria-hidden="true"
				class="pointer-events-none absolute inset-x-2 top-0"
			>
				<BarChart
					data={items}
					orientation="horizontal"
					x="value"
					y="id"
					xDomain={[0, max]}
					xNice={false}
					bandPadding={0}
					height={listHeight}
					axis={false}
					grid={false}
					rule={false}
					highlight={false}
					tooltipContext={false}
				>
					{#snippet marks()}
						{#each items as item, index (item.id)}
							<Bar
								data={item}
								data-slot="bar-chart-bar"
								fill={colors[index]}
								insets={barInsets}
								radius={2}
								rounded="edge"
							/>
						{/each}
					{/snippet}
				</BarChart>
			</div>
		{/if}
	</div>

	{#if legend.length > 0}
		<div
			data-slot="bar-chart-legend"
			class="flex flex-wrap gap-x-4 gap-y-1 px-2 text-xs text-muted-foreground"
		>
			{#each legend as { group, color } (group)}
				<span class="flex min-w-0 items-center gap-1.5">
					<!-- An SVG fill, like the bars: an untrusted colour never reaches a style attribute. -->
					<svg
						aria-hidden="true"
						viewBox="0 0 10 10"
						class="size-2.5 shrink-0"
					>
						<rect
							width="10"
							height="10"
							rx="2"
							fill={color}
						/>
					</svg>
					<span class="min-w-0 wrap-anywhere">{group}</span>
				</span>
			{/each}
		</div>
	{/if}
</div>
