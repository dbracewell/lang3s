<script lang="ts">
	import * as Tooltip from "#lib/components/ui/tooltip/index.ts";
	import {
		networkLayout,
		placeLabels,
		type NetworkEdge,
		type NetworkNode,
	} from "#lib/components/charts/network-graph.ts";
	import { cn } from "#lib/utils.ts";

	type Props = {
		nodes: NetworkNode[];
		edges: NetworkEdge[];
		/** Accessible name of the list of nodes. */
		label: string;
	};

	let { nodes, edges, label }: Props = $props();

	let width = $state(0);
	let height = $state(0);
	const layout = $derived(networkLayout(nodes, edges, width, height));
	const names = $derived(new Map(nodes.map((node) => [node.id, node.label])));

	// By node id. Hidden labels keep their size, so they come back once they fit.
	const labelWidths = $state<Record<string, number>>({});
	const labelHeights = $state<Record<string, number>>({});
	const labelPositions = $derived(
		placeLabels(layout.nodes, labelWidths, labelHeights, width, height),
	);

	/** The id of the node with the open tooltip, which is highlighted. */
	let active = $state<string>();
	const highlighted = $derived(
		new Set(
			layout.edges
				.filter(isActiveEdge)
				.flatMap(({ source, target }) => [source, target])
				.concat(active ?? []),
		),
	);

	function isActiveEdge({ source, target }: NetworkEdge): boolean {
		return source === active || target === active;
	}

	// The tooltip itself ignores touch, so a tap opens it here. The pointerdown closes an open one,
	// so a second tap on the same node must not open it again.
	let opensOnTap = false;

	const fadeClass = "motion-safe:transition-opacity";
	// The focus ring has two colours, so that one of them stands out against any node.
	const nodeClass =
		"block size-full rounded-full ring-2 ring-card outline-none focus-visible:ring-background focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground focus-visible:outline-solid";
</script>

{#snippet circle({ color }: NetworkNode)}
	<!-- An SVG fill, so an untrusted colour never reaches a style attribute. An invalid one inherits. -->
	<svg
		aria-hidden="true"
		viewBox="0 0 2 2"
		class="size-full"
		fill="var(--chart-1)"
	>
		<circle
			cx="1"
			cy="1"
			r="1"
			fill={color}
		/>
	</svg>
{/snippet}

<Tooltip.Provider>
	<div
		class="relative isolate h-96 w-full"
		bind:clientWidth={width}
		bind:clientHeight={height}
	>
		<svg
			aria-hidden="true"
			class="absolute inset-0 size-full stroke-foreground"
		>
			{#each layout.edges as edge, index (index)}
				{@const isActive = isActiveEdge(edge)}
				<line
					data-slot="network-edge"
					data-highlighted={isActive}
					class={cn(
						fadeClass,
						active === undefined
							? "opacity-20"
							: isActive
								? "opacity-60"
								: "opacity-5",
					)}
					x1={edge.x1}
					y1={edge.y1}
					x2={edge.x2}
					y2={edge.y2}
					stroke-width={edge.width}
				/>
			{/each}
		</svg>

		<!-- Safari drops list semantics from unstyled lists without an explicit role. -->
		<ul
			role="list"
			aria-label={label}
		>
			{#each layout.nodes as node (node.id)}
				{@const name = [
					node.label,
					node.group,
					node.value.toLocaleString(),
				]
					.filter(Boolean)
					.join(", ")}
				<li
					data-slot="network-node"
					data-highlighted={highlighted.has(node.id)}
					class={cn(
						"absolute has-focus-visible:z-10",
						fadeClass,
						active !== undefined &&
							!highlighted.has(node.id) &&
							"opacity-20",
					)}
					style:left="{node.x - node.radius}px"
					style:top="{node.y - node.radius}px"
					style:width="{node.radius * 2}px"
					style:height="{node.radius * 2}px"
				>
					<Tooltip.Root
						bind:open={
							() => active === node.id,
							(open) => {
								if (open) active = node.id;
								else if (active === node.id) active = undefined;
							}
						}
					>
						<Tooltip.Trigger
							class={cn(
								nodeClass,
								!node.href && "cursor-default",
							)}
							onpointerdown={({ pointerType }) => {
								opensOnTap =
									pointerType === "touch" &&
									!node.href &&
									active !== node.id;
							}}
							onclick={(event) => {
								// A click from the keyboard has no detail.
								if (!opensOnTap || event.detail === 0) return;
								// Keeps the tooltip's own click handler from closing it.
								event.preventDefault();
								active = node.id;
							}}
						>
							{#snippet child({ props })}
								{#if node.href}
									<!-- eslint-disable svelte/no-navigation-without-resolve -- callers resolve the href -->
									<a
										{...props}
										type={undefined}
										href={node.href}
										aria-label={name}
									>
										{@render circle(node)}
									</a>
									<!-- eslint-enable svelte/no-navigation-without-resolve -->
								{:else}
									<button
										{...props}
										type="button"
										aria-label={name}
									>
										{@render circle(node)}
									</button>
								{/if}
							{/snippet}
						</Tooltip.Trigger>
						<Tooltip.Content class="max-w-[min(20rem,90vw)]">
							<div class="flex min-w-0 flex-col wrap-anywhere">
								<span class="font-medium">{node.label}</span>
								<span class="tabular-nums">
									{node.value.toLocaleString()}
								</span>
								{#if node.group}
									<span>{node.group}</span>
								{/if}
							</div>
						</Tooltip.Content>
					</Tooltip.Root>
				</li>
			{/each}
		</ul>
		<ul
			role="list"
			aria-label={`${label}: connections`}
			class="sr-only"
		>
			{#each layout.edges as { source, target, weight }, index (index)}
				<li>
					{names.get(source)} – {names.get(target)}: {weight.toLocaleString()}
				</li>
			{/each}
		</ul>

		<!-- The nodes already have these names. Clips hidden labels, which could make the page scroll. -->
		<div
			aria-hidden="true"
			class="pointer-events-none absolute inset-0 overflow-hidden"
		>
			{#each layout.nodes as node (node.id)}
				{@const position = labelPositions[node.id]}
				<span
					data-slot="network-label"
					class={cn(
						"absolute px-1 text-xs font-medium whitespace-nowrap text-shadow-[0_0_3px_var(--card),0_0_3px_var(--card),0_0_3px_var(--card)]",
						fadeClass,
						!position && "invisible",
						active !== undefined &&
							!highlighted.has(node.id) &&
							"opacity-20",
					)}
					style:left="{position?.x ?? 0}px"
					style:top="{position?.y ?? 0}px"
					bind:offsetWidth={labelWidths[node.id]}
					bind:offsetHeight={labelHeights[node.id]}
				>
					{node.label}
				</span>
			{/each}
		</div>
	</div>
</Tooltip.Provider>
